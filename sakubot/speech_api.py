"""Authenticated previews and durable verification for the current model settings."""

import base64
import hashlib
import json
import time

from fastapi import Depends, Request
from .management.body import read_body
from pydantic import ValidationError

from . import speech
from .config import ModelConfig
from .plugin import Invocation


KINDS = ('tts', 'asr')


def fingerprint(provider, model, kind):
    options = model.speech.model_dump() if model.speech else None
    payload = [provider.id, provider.api_base, provider.api_key, model.model_id, kind, options, model.extra_body]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def checks_key(model, kind):
    return f'speech-checks:{model.id}:{kind}'


def status(runtime, store, provider, model, kind):
    if not model.enabled or provider and not provider.enabled:
        return {'state': 'disabled', 'message': '模型或供应商已停用'}
    problem = speech.model_issue(runtime, provider, model, kind)
    if problem:
        return {'state': 'needs_configuration', 'message': problem}
    saved = store.kv_get(checks_key(model, kind), {})
    return saved.get(fingerprint(provider, model, kind), {'state': 'untested', 'message': '已配置，待试用'})


def register_speech_api(app, authorize, config, store, runtime):
    dependencies = [Depends(authorize)]

    @app.get('/api/models/speech/status', dependencies=dependencies)
    async def speech_status():
        settings = config.settings
        providers = {provider.id: provider for provider in settings.providers}
        items = {}
        for model in settings.model_entries():
            kinds = [kind for kind in KINDS if getattr(model.capabilities, kind)]
            if kinds:
                items[model.id] = {kind: status(runtime, store, providers.get(model.provider_id), model, kind) for kind in kinds}
        return {'items': items}

    @app.post('/api/models/speech/test', dependencies=dependencies)
    async def test_speech(request: Request):
        data = await read_body(request)
        if not isinstance(data, dict) or data.get('kind') not in KINDS:
            raise ValueError('请选择语音合成或语音识别')
        kind = data['kind']
        if 'model_id' in data:
            identifier = data['model_id']
            model = config.managed_models.get(identifier) if isinstance(identifier, str) else None
            if model is None:
                raise ValueError('所选插件模型不可用')
        else:
            try:
                model = ModelConfig.model_validate(data.get('model'))
            except ValidationError:
                raise ValueError('语音模型参数无效，请核对表单字段') from None
            if model.id in config.managed_owners or model.id.startswith('managed-'):
                raise ValueError('插件管理的模型请使用已登记的配置试用')
        if not model.enabled:
            raise ValueError('模型未启用')
        if not getattr(model.capabilities, kind):
            raise ValueError('请先开启该语音能力')
        settings = config.settings
        provider = next((item for item in settings.providers if item.id == model.provider_id), None)
        problem = speech.model_issue(runtime, provider, model, kind)
        if problem:
            raise ValueError(problem)
        invocation = Invocation('', 'models', origin='dashboard')
        started = time.monotonic()
        message = '试听通过' if kind == 'tts' else '转写通过'
        state = 'passed'
        result = None
        try:
            if kind == 'tts':
                response = await speech.run(runtime, invocation, provider, model, kind, data.get('text'))
                result = {'audio_base64': base64.b64encode(response['audio']).decode('ascii'),
                          'mime': speech.AUDIO_TYPES[response['format']]}
            else:
                audio = speech.decode_audio(data.get('audio_base64'))
                response = await speech.run(runtime, invocation, provider, model, kind, audio, data.get('filename'))
                result = {'text': response['text']}
        except RuntimeError as exc:
            state = 'failed'
            message = str(exc)
            raise
        finally:
            # A draft edit is verified only for the exact settings used in this preview.
            # Local input errors, cancellations, and unexpected failures do not count as a provider check.
            if (state == 'failed' or result is not None) and any(item.id == model.id for item in config.settings.model_entries()):
                key = checks_key(model, kind)
                checks = store.kv_get(key, {})
                checks[fingerprint(provider, model, kind)] = {'state': state, 'message': message, 'at': time.time()}
                store.kv_set(key, dict(sorted(checks.items(), key=lambda item: item[1]['at'])[-6:]))
        result['elapsed_ms'] = int((time.monotonic() - started) * 1000)
        return result
