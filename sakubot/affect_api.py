"""Console access to main-agent affect dimensions."""
from fastapi import Depends, Request


def register_affect_api(app, authorize, runtime, config_lock):
    auth = [Depends(authorize)]

    @app.get('/api/agent-affect', dependencies=auth)
    async def catalog(dimension: str = '', history: int = 0):
        if history:
            return {'items': runtime.affect.history(dimension, history)}
        return {'items': runtime.affect.read()}

    @app.patch('/api/agent-affect', dependencies=auth)
    async def update(request: Request):
        data = await request.json()
        if not isinstance(data, dict) or set(data) - {'dimension', 'value', 'note', 'text'} or 'dimension' not in data or ('value' not in data and 'text' not in data):
            raise ValueError('更新参数无效')
        async with config_lock:
            if 'text' in data:
                return runtime.affect.set_text(data['dimension'], data['text'], by='console')
            return runtime.affect.update(data['dimension'], data['value'], by='console', note=data.get('note', ''))

    @app.delete('/api/agent-affect/{dimension}', dependencies=auth)
    async def clear(dimension: str):
        async with config_lock:
            return runtime.affect.clear(dimension)