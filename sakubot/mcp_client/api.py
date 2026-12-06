"""Authenticated console API for the framework MCP client."""
from fastapi import Depends, Request


def register(app, authorize, runtime):
    @app.get('/api/mcp', dependencies=[Depends(authorize)])
    async def state():
        return runtime.mcp.state()

    @app.post('/api/mcp/actions', dependencies=[Depends(authorize)])
    async def action(request: Request):
        return {'result': None, 'state': await runtime.mcp.action(await request.json())}
