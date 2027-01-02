import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from .management.body import read_body
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import __version__
from .data_version import guard_worker
from .auth import require_admin
from .management import router as management
from .config import Config, Settings
from .event_log import list_events, read_wakes, wake_detail
from .model_api import register_model_api
from .speech_api import register_speech_api
from .console_api import register_console_api
from .agent_api import register_agent_api
from .skill_api import register_skill_api
from .wake_prompt_api import register_wake_prompt_api
from .chat import register_chat_api
from .runtime import Runtime
from .store import Store


guard_worker()
config = Config()
store = Store(config.root)
config.migrate_builtin_settings(store)
runtime = Runtime(config, store)
config_lock = runtime.control.lock
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    await runtime.start()
    print("SakuBot " + __version__ + " 已启动；管理令牌保存在 /data/admin_token。", flush=True)
    try:
        yield
    finally:
        await runtime.stop()
        store.db.close()


app = FastAPI(title="SakuBot", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)


async def authorize(authorization: str = Header(default="", include_in_schema=False)):
    require_admin(authorization, config.token)


@app.middleware("http")
async def headers(request, call_next):
    if management.is_v1(request):
        request.state.request_id = uuid.uuid4().hex
    if os.getenv('SAKUBOT_TRIAL') and request.url.path != '/api/update-health':
        if management.is_v1(request):
            return management.failure(request, 503, '正在验证新版本')
        return JSONResponse(status_code=503, content={'detail': '正在验证新版本'})
    response = await call_next(request)
    if management.is_v1(request):
        response.headers['X-Request-ID'] = request.state.request_id
        response.headers['X-API-Version'] = '1'
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if "Content-Security-Policy" not in response.headers:
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'"
    if request.url.path.startswith("/extensions/"):
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'self'"
    if request.url.path.startswith(("/api/", "/hooks/", "/endpoints/")):
        if getattr(request.scope.get("endpoint"), "__name__", "") not in ("persona_avatar", "plugin_icon") or response.status_code != 200:
            response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValueError)
async def value_error(request, exc):
    if management.is_v1(request):
        if isinstance(exc, ValidationError):
            return management.failure(request, 422, '请求参数无效')
        return management.failure(request, 400, str(exc)[:500])
    return JSONResponse(status_code=400, content={"detail": str(exc)[:500]})


@app.exception_handler(RuntimeError)
async def runtime_error(request, exc):
    if management.is_v1(request):
        return management.failure(request, 409, str(exc)[:500])
    return JSONResponse(status_code=409, content={"detail": str(exc)[:500]})


@app.get("/api/update-health")
async def update_health(request: Request):
    if not os.getenv('SAKUBOT_TRIAL') or request.headers.get('X-SakuBot-Boot') != runtime.control.boot_id:
        raise HTTPException(404)
    if runtime.error or not runtime.sources_started or not (STATIC / 'index.html').is_file():
        raise HTTPException(503)
    store.one('SELECT 1')
    return __version__


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/chat")
@app.get("/chat/")
async def chat_index():
    page = STATIC / "chat.html"
    return FileResponse(page if page.is_file() else STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/api/timezones", dependencies=[Depends(authorize)])
async def timezones():
    from zoneinfo import available_timezones
    return sorted(available_timezones() - {'localtime', 'posixrules'})


@app.get("/api/status", dependencies=[Depends(authorize)])
async def status():
    from .runtime_info import runtime_metadata
    meta = runtime_metadata()
    return {
        "version": meta["version"],
        "runtime_version": meta["runtime_version"],
        "min_runtime_version": meta["min_runtime_version"],
        **runtime.status(),
    }


@app.post('/api/chat/compress-context', dependencies=[Depends(authorize)])
async def compress_main_context(request: Request):
    data = await read_body(request)
    if not isinstance(data, dict) or data.get('confirmation') != '压缩':
        raise ValueError('请确认压缩主对话上下文')
    from .manual_compression import begin
    async with config_lock:
        return begin(runtime)


@app.post('/api/chat/clear-context', dependencies=[Depends(authorize)])
async def clear_main_context(request: Request):
    data = await read_body(request)
    if not isinstance(data, dict) or data.get('confirmation') != '清除':
        raise ValueError('请输入清除以确认操作')
    async with config_lock:
        try:
            return runtime.clear_main_context()
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None


@app.post('/api/chat/retry', dependencies=[Depends(authorize)])
async def retry_main_wake(request: Request):
    data = await read_body(request)
    if not isinstance(data, dict) or type(data.get('event_id')) is not int:
        raise ValueError('唤醒消息 ID 无效')
    async with config_lock:
        return await runtime.chat.retry(data['event_id'])


@app.post('/api/chat/rollback', dependencies=[Depends(authorize)])
async def rollback_main_context(request: Request):
    data = await read_body(request)
    if not isinstance(data, dict) or data.get('confirmation') != '回退':
        raise ValueError('请确认回退主对话')
    if type(data.get('event_id')) is not int or type(data.get('revision')) is not int:
        raise ValueError('回退位置无效')
    from .context_rollback import rollback
    async with config_lock:
        return rollback(runtime, data['event_id'], data['revision'])


@app.get("/api/config", dependencies=[Depends(authorize)])
async def get_config():
    return config.public()


@app.patch("/api/admin-token", dependencies=[Depends(authorize)])
async def change_admin_token(request: Request):
    data = await read_body(request)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not 1 <= len(token) <= 256 or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise ValueError("令牌格式不正确")
    async with config_lock:
        config.atomic(config.root / "admin_token", token + "\n")
        config.token = token
        store.log("info", "console", "admin_token.changed")
    return {"ok": True}


@app.put("/api/config", dependencies=[Depends(authorize)])
async def put_config(request: Request):
    draft = await read_body(request)
    return await apply_config(draft)


async def apply_config(draft):
    return await runtime.control.configuration.apply(draft)


@app.patch("/api/config", dependencies=[Depends(authorize)])
async def patch_config(request: Request):
    data = await read_body(request)
    fields = {
        "model": {"main_model_id", "lightweight_model_id", "tts_model_id"},
        "runtime": {"enabled"},
        "conversation": {"conversation"},
        "settings": {"timezone", "request_retry", "progress_reminder", "wake_prompt_template", "main_persona_id", "max_steps", "unlimited_steps", "context_chars", "agent_concurrency", "main_fork_tools_enabled", "compression_enabled", "compression_mode", "compression_threshold", "compression_idle_threshold", "compression_idle_min_minutes", "compression_idle_max_minutes", "conversation"},
    }
    section = data.get("section")
    values = data.get("values")
    if section not in fields or not isinstance(values, dict) or set(values) - fields[section]:
        raise ValueError("配置字段不正确")
    if section == 'conversation':
        async with config_lock:
            settings = Settings.model_validate({**config.settings.model_dump(), **values})
            config.save(settings)
            runtime.model.settings = settings
            runtime.live.publish('conversation.settings', **settings.conversation.model_dump())
        return {'ok': True, 'config': config.public()}
    if section == "runtime":
        async with config_lock:
            await runtime.set_main_enabled(values.get("enabled"))
        return {"ok": True, "config": config.public()}
    result = await runtime.control.configuration.patch(values)
    reviewed = store.kv_get("console_setup", {})
    reviewed[section] = True
    store.kv_set("console_setup", reviewed)
    return result


@app.get("/api/setup", dependencies=[Depends(authorize)])
async def setup():
    settings = config.settings
    return {
        "completed": {
            "model": settings.model_ready(),
            "agent": any(item["id"] == runtime.agents.profile("main")["effective_persona_id"] for item in runtime.personas.list()),
        },
        "optional": [],
        "steps": runtime.registry.onboarding(),
        "plugins": runtime.registry.installed_catalog(),
    }


@app.get("/api/events", dependencies=[Depends(authorize)])
async def events(before: int = 0, limit: int = Query(50, ge=1, le=100), status: str = "", query: str = "", kind: str = ""):
    return list_events(store, before, limit, status, query, kind)


@app.get('/api/wake-log', dependencies=[Depends(authorize)])
async def wake_log(before: str = '', limit: int = Query(30, ge=1, le=100), status: str = '', query: str = ''):
    return await asyncio.to_thread(read_wakes, config.root, before, limit, status, query)


@app.post("/api/events", dependencies=[Depends(authorize)])
async def emit_event(request: Request):
    data = await read_body(request)
    return await runtime.emit(data.get("kind", "context"), "dashboard", data.get("text", ""),
        actor="owner", label="管理页面",
        target=runtime.main_target(), include_context=bool(data.get("include_context")),
        send_result_to_source=data.get("send_result_to_source", True) if data.get("kind", "context") != "context" else True,
        temporary_context=data.get("temporary_context", ""), wake_details=data.get("wake_details"),
        message_tail=data.get('message_tail'), priority=100)


@app.post("/api/events/{identifier}/cancel", dependencies=[Depends(authorize)])
async def cancel_event(identifier: int):
    return runtime.cancel_wake(identifier)


@app.get("/api/runs", dependencies=[Depends(authorize)])
async def runs():
    return store.rows("SELECT id,event_id,started,finished,status,error FROM runs ORDER BY started DESC LIMIT 100")


@app.get("/api/runs/{identifier}", dependencies=[Depends(authorize)])
async def run(identifier: str):
    row = store.run_record(identifier)
    if not row:
        raise HTTPException(404, "运行不存在")
    row["tool_calls"] = store.rows("SELECT * FROM tool_calls WHERE run_id=? ORDER BY id", (identifier,))
    return row


@app.get('/api/runs/{identifier}/wake-detail', dependencies=[Depends(authorize)])
async def run_wake_detail(identifier: str, event_id: int | None = Query(None, ge=1)):
    detail = wake_detail(store, identifier, event_id)
    if detail is None:
        raise HTTPException(404, '运行不存在')
    return detail


@app.get("/api/deliveries", dependencies=[Depends(authorize)])
async def deliveries():
    return store.rows("SELECT * FROM deliveries ORDER BY at DESC LIMIT 100")


register_model_api(app, authorize, config, store, runtime, config_lock, apply_config)
register_speech_api(app, authorize, config, store, runtime)
from .tts_voice_api import register_tts_voice_api
register_tts_voice_api(app, authorize, runtime)

register_console_api(app, authorize, config, store, runtime, config_lock)
from .marketplace_api import register_marketplace_api
register_marketplace_api(app, authorize, runtime)
from .apis.api import register as register_service_api
register_service_api(app, authorize, runtime)
from .mcp_client.api import register as register_mcp_api
register_mcp_api(app, authorize, runtime)

register_agent_api(app, authorize, config, store, runtime, config_lock)

register_skill_api(app, authorize, runtime)

register_chat_api(app, authorize, runtime, config)
from .endpoint_api import register_endpoint
uploads = register_endpoint(app, runtime, authorize)
register_wake_prompt_api(app, authorize, runtime)
from .states.api import register as register_states_api
register_states_api(app, authorize, runtime)

from .artifacts import register_artifacts
register_artifacts(app, runtime)

management.install(app, uploads, runtime, authorize)
