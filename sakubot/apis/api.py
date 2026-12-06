"""Console-only administration and the separately authenticated service ingress."""
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from .catalog import METHODS


def register(app, authorize, runtime):
    auth = [Depends(authorize)]

    @app.api_route('/endpoints/{path:path}', methods=list(METHODS))
    async def ingress(path: str, request: Request):
        return await runtime.apis.dispatch(path, request)

    @app.get('/api/service-endpoints', dependencies=auth)
    async def catalog():
        return {**runtime.apis.action({'action': 'list'}), 'settings': runtime.apis.catalog.settings(),
                'states': runtime.states.list(), 'keys': runtime.apis.keys.list()}

    @app.post('/api/service-endpoints/actions', dependencies=auth)
    async def action(request: Request):
        return runtime.apis.action(await request.json())

    @app.put('/api/service-endpoints/settings', dependencies=auth)
    async def settings(request: Request):
        return runtime.apis.catalog.save_settings(await request.json())

    @app.get('/api/service-endpoints/openapi.json', dependencies=auth)
    async def documentation():
        from .documentation import openapi
        return JSONResponse(openapi(runtime.apis), headers={'Content-Disposition': 'attachment; filename="sakubot-openapi.json"'})

    @app.post('/api/service-endpoints/keys', dependencies=auth)
    async def create_key(request: Request):
        return runtime.apis.keys.create((await request.json()).get('name'))

    @app.put('/api/service-endpoints/keys/{identifier}', dependencies=auth)
    async def rename_key(identifier: str, request: Request):
        return runtime.apis.keys.rename(identifier, (await request.json()).get('name'))

    @app.delete('/api/service-endpoints/keys/{identifier}', dependencies=auth)
    async def delete_key(identifier: str):
        return runtime.apis.keys.delete(identifier)
