import asyncio
import json
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import __version__
from .config import Config, Settings
from .model_api import register_model_api
from .console_api import register_console_api
from .agent_api import register_agent_api
from .skill_api import register_skill_api
from .wake_prompt_api import register_wake_prompt_api
from .affect_api import register_affect_api
from .chat import register_chat_api
from .runtime import Runtime
from .store import Store


config = Config()
store = Store(config.root)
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


async def authorize(authorization: str = Header(default="")):
    if not secrets.compare_digest(authorization, "Bearer " + config.token):
        raise HTTPException(401, "管理令牌不正确")


@app.middleware("http")
async def headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    if request.url.path.startswith("/extensions/"):
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'"
    if request.url.path.startswith(("/api/", "/hooks/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse(status_code=400, content={"detail": str(exc)[:500]})


@app.exception_handler(RuntimeError)
async def runtime_error(request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)[:500]})


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/api/status", dependencies=[Depends(authorize)])
async def status():
    return {"version": __version__, **runtime.status()}


@app.post('/api/chat/compress-context', dependencies=[Depends(authorize)])
async def compress_main_context(request: Request):
    data = await request.json()
    if not isinstance(data, dict) or data.get('confirmation') != '压缩':
        raise ValueError('请确认压缩主对话上下文')
    from .manual_compression import begin
    async with config_lock:
        return begin(runtime)


@app.post('/api/chat/clear-context', dependencies=[Depends(authorize)])
async def clear_main_context(request: Request):
    data = await request.json()
    if not isinstance(data, dict) or data.get('confirmation') != '清除':
        raise ValueError('请输入清除以确认操作')
    async with config_lock:
        try:
            return runtime.clear_main_context()
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None


@app.post('/api/chat/retry', dependencies=[Depends(authorize)])
async def retry_main_wake(request: Request):
    data = await request.json()
    if not isinstance(data, dict) or type(data.get('event_id')) is not int:
        raise ValueError('唤醒消息 ID 无效')
    async with config_lock:
        return await runtime.chat.retry(data['event_id'])


@app.post('/api/chat/rollback', dependencies=[Depends(authorize)])
async def rollback_main_context(request: Request):
    data = await request.json()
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
    data = await request.json()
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
    draft = await request.json()
    return await apply_config(draft)


async def apply_config(draft):
    return await runtime.control.configuration.apply(draft)


@app.patch("/api/config", dependencies=[Depends(authorize)])
async def patch_config(request: Request):
    data = await request.json()
    fields = {
        "model": {"main_model_id", "lightweight_model_id"},
        "runtime": {"enabled"},
        "conversation": {"conversation"},
        "settings": {"request_retry", "progress_reminder", "wake_prompt_template", "main_persona_id", "max_steps", "context_chars", "agent_concurrency", "compression_enabled", "compression_threshold", "compression_notice", "conversation"},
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
    result = await apply_config({**config.settings.model_dump(), **values})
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


def attach_display(rows):
    """Add the rendered wake input and first-request counts to event rows."""
    from .wake_content import event_message
    for row in rows:
        try:
            summary = json.loads(row.pop('summary', '') or '{}')
        except (TypeError, ValueError):
            summary = {}
        if row.get('kind') != 'wake':
            row['display_text'] = row.get('text', '')
            continue
        row['injection_count'] = summary.get('injection_count')
        row['tool_count'] = summary.get('tool_count')
        if row.get('source') == 'agent-instance':
            row['display_text'] = summary.get('display_text') or row.get('text', '')
        else:
            try:
                row['display_text'] = event_message(row)['content']
            except (TypeError, ValueError, KeyError):
                row['display_text'] = row.get('text', '')
    return rows


@app.get("/api/events", dependencies=[Depends(authorize)])
async def events(before: int = 0, limit: int = Query(50, ge=1, le=100), status: str = "", query: str = "", kind: str = ""):
    rows = store.rows("""SELECT events.*, coalesce((SELECT r.id FROM runs r WHERE r.event_id=events.id ORDER BY r.started DESC LIMIT 1),'') AS run_id,
      coalesce((SELECT r.summary FROM runs r WHERE r.event_id=events.id ORDER BY r.started DESC LIMIT 1),'') AS summary
      FROM events WHERE id<? AND (?='' OR status=?)
      AND instr(text,?)>0 AND (?='' OR kind=?) ORDER BY id DESC LIMIT ?""",
      (before or 9223372036854775807, status, status, query, kind, kind, limit))
    attach_display(rows)
    return {"items": rows, "next_before": rows[-1]["id"] if rows else None}


@app.get('/api/wake-log', dependencies=[Depends(authorize)])
async def wake_log(before: str = '', limit: int = Query(30, ge=1, le=100), status: str = '', query: str = ''):
    try:
        cursor = json.loads(before) if before else None
        if cursor is not None and (not isinstance(cursor, list) or len(cursor) != 2 or not isinstance(cursor[0], (int, float)) or not isinstance(cursor[1], str)):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('分页游标无效') from None
    rows = store.rows("""SELECT * FROM (
        SELECT e.id, e.uid, e.at, e.kind, e.source, e.actor, e.label, e.target, e.text, e.meta, e.status,
          e.priority, e.expires, e.error, 'e:' || e.id AS sort_key,
          coalesce((SELECT r.id FROM runs r WHERE r.event_id=e.id ORDER BY r.started DESC LIMIT 1),'') AS run_id,
          coalesce((SELECT r.summary FROM runs r WHERE r.event_id=e.id ORDER BY r.started DESC LIMIT 1),'') AS summary
        FROM events e WHERE e.kind='wake'
        UNION ALL
        SELECT 'agent:' || r.id AS id, 'agent:' || r.id AS uid, r.started AS at, 'wake' AS kind,
          'agent-instance' AS source, '' AS actor,
          coalesce(json_extract(r.trace,'$.agent_profile.name'), json_extract(r.trace,'$.agent_id'), 'Agent') AS label,
          coalesce(json_extract(r.trace,'$.agent_id'),'') AS target,
          coalesce(json_extract(r.trace,'$.wake_goal'),'') AS text, '{}' AS meta, r.status,
          0 AS priority, 0 AS expires, r.error, 'r:' || r.id AS sort_key, r.id AS run_id,
          coalesce(r.summary,'') AS summary
        FROM runs r WHERE r.event_id IS NULL AND json_valid(r.trace)
      ) WHERE (?='' OR status=?) AND (instr(text,?)>0 OR instr(label,?)>0 OR instr(target,?)>0)
        AND (? IS NULL OR at<? OR (at=? AND sort_key<?))
      ORDER BY at DESC, sort_key DESC LIMIT ?""",
        (status, status, query, query, query, cursor[0] if cursor else None, cursor[0] if cursor else None,
         cursor[0] if cursor else None, cursor[1] if cursor else '', limit))
    next_before = json.dumps([rows[-1]['at'], rows[-1]['sort_key']], separators=(',', ':')) if rows else None
    for row in rows:
        row.pop('sort_key', None)
    attach_display(rows)
    return {'items': rows, 'next_before': next_before}


@app.post("/api/events", dependencies=[Depends(authorize)])
async def emit_event(request: Request):
    data = await request.json()
    return await runtime.emit(data.get("kind", "context"), "dashboard", data.get("text", ""),
        actor="owner", label="管理页面",
        target=runtime.main_target(), include_context=bool(data.get("include_context")),
        send_result_to_source=data.get("send_result_to_source", True) if data.get("kind", "context") != "context" else True,
        temporary_context=data.get("temporary_context", ""), wake_details=data.get("wake_details"), priority=100)


@app.post("/api/events/{identifier}/cancel", dependencies=[Depends(authorize)])
async def cancel_event(identifier: int):
    return runtime.cancel_wake(identifier)


@app.get("/api/runs", dependencies=[Depends(authorize)])
async def runs():
    return store.rows("SELECT id,event_id,started,finished,status,error FROM runs ORDER BY started DESC LIMIT 100")


@app.get("/api/runs/{identifier}", dependencies=[Depends(authorize)])
async def run(identifier: str):
    row = store.one("SELECT * FROM runs WHERE id=?", (identifier,))
    if not row:
        raise HTTPException(404, "运行不存在")
    row["tool_calls"] = store.rows("SELECT * FROM tool_calls WHERE run_id=? ORDER BY id", (identifier,))
    return row


@app.get("/api/deliveries", dependencies=[Depends(authorize)])
async def deliveries():
    return store.rows("SELECT * FROM deliveries ORDER BY at DESC LIMIT 100")


register_model_api(app, authorize, config, store, runtime, config_lock, apply_config)

register_console_api(app, authorize, config, store, runtime, config_lock)

register_agent_api(app, authorize, config, store, runtime, config_lock)

register_skill_api(app, authorize, runtime)

register_chat_api(app, authorize, runtime, config)
register_wake_prompt_api(app, authorize, runtime)
register_affect_api(app, authorize, runtime, config_lock)
from .states.api import register as register_states_api
register_states_api(app, authorize, runtime)

from .artifacts import register_artifacts
register_artifacts(app, runtime)
