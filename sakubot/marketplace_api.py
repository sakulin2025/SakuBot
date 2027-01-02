"""Authenticated console API for the GitHub PR-based plugin marketplace."""
from fastapi import Depends, HTTPException, Query, Request
from .management.body import read_body


def register_marketplace_api(app, authorize, runtime):
    auth = [Depends(authorize)]

    def trigger_updates():
        trigger = getattr(runtime, 'trigger_update_check', None)
        if callable(trigger):
            trigger()

    @app.get('/api/plugin-marketplace', dependencies=auth)
    async def marketplace_catalog(refresh: bool = Query(False)):
        result = await runtime.marketplace.snapshot(refresh=refresh)
        trigger_updates()
        return result

    @app.post('/api/plugin-marketplace/refresh', dependencies=auth)
    async def refresh_marketplace(request: Request):
        body = await request.body()
        if not body:
            data = {}
        else:
            try:
                data = await read_body(request)
            except Exception:
                raise HTTPException(422, '请求格式无效') from None
            if not isinstance(data, dict):
                raise HTTPException(422, '请求格式无效')
        source_id = data.get('source_id', '')
        if not isinstance(source_id, str):
            raise ValueError('市场源 ID 无效')
        result = await runtime.marketplace.snapshot(refresh=True, source_id=source_id.strip())
        trigger_updates()
        return result

    @app.put('/api/plugin-marketplace/settings', dependencies=auth)
    async def update_marketplace_settings(request: Request):
        try:
            data = await read_body(request)
        except Exception:
            raise HTTPException(422, '请求格式无效') from None
        return await runtime.marketplace.update_settings(data)

    @app.post('/api/plugin-marketplace/install', dependencies=auth)
    async def install_marketplace_plugin(request: Request):
        try:
            data = await read_body(request)
        except Exception:
            raise HTTPException(422, '请求格式无效') from None
        if not isinstance(data, dict):
            raise HTTPException(422, '请求格式无效')
        return await runtime.marketplace.install(
            data.get('source_id', ''),
            data.get('package_id', ''),
            enable=data.get('enable', False),
            use_mirror=data.get('use_mirror', False),
        )
