"""Authenticated system voice catalog. Plugins own their declarations."""
from fastapi import Depends, Request
from .management.body import read_body
from . import tts_voices


def register_tts_voice_api(app, authorize, runtime):
    deps = [Depends(authorize)]

    @app.get('/api/speech/voices', dependencies=deps)
    async def voices():
        return {'items':tts_voices.listing(runtime), 'main_voice_id':tts_voices.catalog(runtime)['main_voice_id']}

    @app.put('/api/speech/main-voice', dependencies=deps)
    async def main_voice(request: Request):
        data = await read_body(request)
        if not isinstance(data, dict) or set(data) != {'voice_id'} or not isinstance(data['voice_id'], str) or not data['voice_id']:
            raise ValueError('请选择主音色')
        async with runtime.control.lock:
            return tts_voices.select_main(runtime, data['voice_id'])

    @app.post('/api/speech/voices', dependencies=deps)
    async def create(request: Request):
        async with runtime.control.lock:
            return tts_voices.upsert(runtime, await read_body(request))

    @app.put('/api/speech/voices/{identifier}', dependencies=deps)
    async def update(identifier: str, request: Request):
        async with runtime.control.lock:
            return tts_voices.upsert(runtime, await read_body(request), identifier)

    @app.delete('/api/speech/voices/{identifier}', dependencies=deps)
    async def delete(identifier: str):
        async with runtime.control.lock:
            return tts_voices.delete(runtime, identifier)
