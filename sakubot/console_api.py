import uuid
from pathlib import Path

from starlette.background import BackgroundTask
from .components import canonical, required
from .personas import NOTICE_DEFAULTS
from .plugin import Invocation
from .plugin_icons import SVG_SANDBOX_CSP
from .plugin_packages import MAX_ARCHIVE, export_package, install_archive, program_path
from .planning_overview import overview

from fastapi import Depends, HTTPException, Query, Request
from .management.body import read_body
from fastapi.responses import FileResponse, RedirectResponse, Response


def register_console_api(app, authorize, config, store, runtime, config_lock):
    auth = [Depends(authorize)]
    from .console_state import register_state
    register_state(app, runtime, config)

    @app.api_route('/hooks/{plugin}/{path:path}', methods=['GET','POST','PUT','PATCH','DELETE'])
    async def plugin_webhook(plugin: str, path: str, request: Request):
        return await runtime.registry.dispatch(plugin, path, request, webhook=True)

    @app.get("/api/plugin-registry", dependencies=auth)
    async def plugin_registry():
        from .plugin import PAGE_GROUPS
        return {"revision": runtime.registry.revision, "pages": runtime.registry.page_manifest(),
            "plugins": runtime.registry.installed_catalog(),
            "page_groups": [{'id': key, 'label': value[0], 'order': value[1], 'builtin_only': key == 'system'} for key, value in PAGE_GROUPS.items()]}

    @app.patch("/api/plugins/{identifier}", dependencies=auth)
    async def toggle_plugin(identifier: str, request: Request):
        data = await read_body(request)
        await runtime.control.plugins.toggle(identifier, data.get('enabled'))
        return await plugin_registry()

    @app.get('/api/system-control', dependencies=auth)
    async def system_control():
        return runtime.control.status()

    @app.get('/api/planning/overview', dependencies=auth)
    async def planning_overview():
        services = {plugin.id: plugin.service for plugin in runtime.registry.plugins if plugin.id in ('arrangements', 'timers')}
        if len(services) != 2:
            raise HTTPException(503, '待办调度暂不可用')
        return overview(services['arrangements'], services['timers'])

    @app.post('/api/system-tasks/read', dependencies=auth)
    async def read_tasks(ids: list[str]):
        runtime.system_tasks.acknowledge(ids)
        return {'ok': True}

    @app.post('/api/system-tasks/{identifier}/retry', dependencies=auth)
    async def retry_task(identifier: str):
        return runtime.system_tasks.retry(identifier, runtime.control.submit)

    @app.get('/api/system-tasks', dependencies=auth)
    async def task_history(before: int | None = Query(None, ge=1, le=9223372036854775807)):
        return runtime.system_tasks.history(before)

    @app.get('/api/system-operations', dependencies=auth)
    async def system_operations():
        return runtime.control.operations.list()

    @app.get('/api/system-operations/{identifier}', dependencies=auth)
    async def system_operation(identifier: str):
        return runtime.control.operations.get(identifier)

    @app.post('/api/system-operations', dependencies=auth)
    async def submit_operation(request: Request):
        data = await read_body(request)
        return runtime.control.submit(data.get('action'), data.get('payload', {}))

    @app.delete('/api/system-operations/{identifier}', dependencies=auth)
    async def cancel_operation(identifier: str):
        return runtime.control.operations.cancel(identifier)

    @app.get('/api/plugins/{identifier}/settings', dependencies=auth)
    async def plugin_settings(identifier: str):
        from .plugin_settings import public
        return public(runtime, identifier)

    @app.put('/api/plugins/{identifier}/settings', dependencies=auth)
    async def save_plugin_settings(identifier: str, request: Request):
        from .plugin_settings import save
        data = await read_body(request)
        async with config_lock:
            return await save(runtime, identifier, data)

    @app.post("/api/plugins/{identifier}/reload", dependencies=auth)
    async def reload_plugin(identifier: str):
        await runtime.control.plugins.reload(identifier)
        return await plugin_registry()

    @app.get('/api/update-check', dependencies=auth)
    async def update_check():
        result = await runtime.check_updates()
        return result['system']

    @app.post('/api/update-check/run', dependencies=auth)
    async def run_update_check():
        return await runtime.check_updates(force=True)

    @app.post('/api/update-check/ignore', dependencies=auth)
    async def ignore_update(request: Request):
        try:
            data = await read_body(request)
        except Exception:
            data = None
        version = data.get('version') if isinstance(data, dict) else None
        return await runtime.update_check.ignore(version)

    @app.get('/api/plugins/{identifier}/development', dependencies=auth)
    async def development_status(identifier: str):
        from .control.development import status
        return await status(runtime, identifier)

    @app.get('/api/plugins/{identifier}/marketplace-candidates', dependencies=auth)
    async def marketplace_candidates(identifier: str):
        from .control.development import candidates
        return await candidates(runtime, identifier)

    @app.post('/api/plugins/{identifier}/development/{action}', dependencies=auth)
    async def change_development(identifier: str, action: str, payload: dict):
        if action not in ('dev_enable','dev_bind','dev_unbind','dev_apply','dev_exit',
                          'marketplace_update','convert_marketplace'):
            raise HTTPException(404, '未知插件操作')
        from .control.development import is_immediate
        request_payload = {**payload, 'id': identifier}
        if is_immediate(runtime, action, request_payload):
            return await runtime.control.development_change(action, request_payload)
        return runtime.control.submit('plugin.' + action, request_payload)

    @app.delete("/api/plugins/{identifier}", dependencies=auth)
    async def delete_plugin(identifier: str, purge: bool = Query(False), confirm: bool = Query(False)):
        await runtime.control.plugins.delete(identifier, purge=purge, confirm=confirm)
        return await plugin_registry()

    @app.post('/api/plugin-packages/import', dependencies=auth)
    async def upload_plugin(request: Request, include_data: bool = Query(False)):
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > MAX_ARCHIVE:
                raise HTTPException(413, '插件包超过50 MiB')
        async with config_lock:
            result = await install_archive(config, store, bytes(content), include_data)
            runtime.registry.errors.pop(result['name'], None)
            runtime.registry.revision = uuid.uuid4().hex
        return result

    @app.get('/api/plugins/{identifier}/export', dependencies=auth)
    async def download_plugin(identifier: str, include_data: bool = Query(False)):
        path = await runtime.control.plugins.export_archive(identifier, include_data)
        return FileResponse(path, filename=identifier+'.zip', media_type='application/zip',
            background=BackgroundTask(path.unlink, missing_ok=True))

    methods = ["GET", "POST", "PUT", "PATCH", "DELETE"]

    @app.api_route("/api/system/{owner}/{path:path}", methods=methods, dependencies=auth)
    async def system_api(owner: str, path: str, request: Request):
        if not required(owner):
            raise HTTPException(404, "系统能力不存在")
        return await runtime.registry.dispatch(owner, path, request)

    # Keep existing clients working while native panels use the system namespace.
    @app.api_route("/api/extensions/{plugin}/{path:path}", methods=methods, dependencies=auth)
    async def plugin_api(plugin: str, path: str, request: Request):
        return await runtime.registry.dispatch(plugin, path, request)

    @app.get("/extensions/{plugin}/{page}")
    async def plugin_redirect(plugin: str, page: str):
        if not runtime.registry.loaded(plugin) or (plugin, page) not in runtime.registry.pages:
            raise HTTPException(404)
        return RedirectResponse(f"/extensions/{plugin}/{page}/")

    @app.get("/extensions/{plugin}/{page}/{asset:path}")
    async def plugin_asset(plugin: str, page: str, asset: str):
        definition = runtime.registry.pages.get((plugin, page))
        if not definition or not runtime.registry.loaded(plugin):
            raise HTTPException(404)
        root = definition["directory"]
        file = (root / (asset or "index.html")).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise HTTPException(404)
        return FileResponse(file, headers={"Cache-Control": "no-cache"})

    @app.get("/api/plugins/{identifier}/icon/{version}", dependencies=auth)
    async def plugin_icon(identifier: str, version: str):
        resource = runtime.registry.plugin_icon_resource(identifier, version)
        if resource is None:
            raise HTTPException(404, '插件图标不存在')
        mime, content = resource
        headers = {
            'Cache-Control': 'private, max-age=31536000, immutable',
            'Vary': 'Authorization',
            'X-Content-Type-Options': 'nosniff',
        }
        if mime == 'image/svg+xml':
            headers['Content-Security-Policy'] = SVG_SANDBOX_CSP
        return Response(content, media_type=mime, headers=headers)

    @app.get("/api/personas", dependencies=auth)
    async def personas():
        return runtime.personas.list()

    @app.get("/api/personas/{identifier}", dependencies=auth)
    async def persona(identifier: str):
        return runtime.personas.get(identifier)

    @app.get("/api/personas/{identifier}/avatar/{version}", dependencies=auth)
    async def persona_avatar(identifier: str, version: str):
        resource = runtime.personas.avatar_resource(identifier, version)
        if resource is None:
            raise HTTPException(404, '头像不存在')
        mime, content = resource
        return Response(content, media_type=mime, headers={
            'Cache-Control': 'private, max-age=31536000, immutable',
            'Vary': 'Authorization', 'X-Content-Type-Options': 'nosniff',
        })

    @app.post("/api/personas", dependencies=auth)
    async def save_persona(request: Request):
        data = await read_body(request)
        return runtime.personas.save(data.get("name"), data.get("prompt"), data.get("id", ""),
            **{key: data[key] for key in ("visible_plugins", "avatar", *NOTICE_DEFAULTS) if key in data})

    @app.delete("/api/personas/{identifier}", dependencies=auth)
    async def delete_persona(identifier: str):
        runtime.personas.delete(identifier)
        return {"ok": True}

    @app.get("/api/functions", dependencies=auth)
    async def functions(agent_id: str = "main"):
        invocation = Invocation('catalog', runtime.main_target(), agent_id=agent_id, instance=runtime.agents.get(agent_id))
        return {"items": runtime.function_catalog(agent_id), "model_id": runtime.agents.profile(agent_id)["effective_model_id"],
            "tool_loading": 'eager' if runtime.registry.eager_tools(invocation) else 'deferred',
            "registry_revision": runtime.registry.revision}

    @app.get("/api/logs", dependencies=auth)
    async def logs(before: int = 0, limit: int = Query(100, ge=1, le=200), level: str = "", source: str = "", run_id: str = "", query: str = ""):
        rows = store.rows("""SELECT * FROM logs WHERE id<? AND (?='' OR level=?) AND (?='' OR source=?)
            AND (?='' OR run_id=?) AND instr(event || data,?)>0 ORDER BY id DESC LIMIT ?""",
            (before or 9223372036854775807, level, level, source, source, run_id, run_id, query, limit))
        return {"items": rows, "next_before": rows[-1]["id"] if rows else None}

    @app.get("/api/tool-calls", dependencies=auth)
    async def tool_calls(before: int = 0, limit: int = Query(100, ge=1, le=200), run_id: str = "", plugin_id: str = "", status: str = "", query: str = ""):
        rows = store.rows("""SELECT * FROM tool_calls WHERE id<? AND (?='' OR run_id=?) AND (?='' OR plugin_id=?)
            AND (?='' OR status=?) AND instr(tool_name,?)>0 ORDER BY id DESC LIMIT ?""",
            (before or 9223372036854775807, run_id, run_id, plugin_id, plugin_id, status, status, query, limit))
        return {"items": rows, "next_before": rows[-1]["id"] if rows else None}
