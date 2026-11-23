"""Non-streaming speech adapters for model previews and service callers."""

import asyncio
import base64
import io
import json
import wave
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory
import re
import time

import httpx


AUDIO_TYPES = {'wav': 'audio/wav', 'mp3': 'audio/mpeg'}


def configuration_issue(provider, model, kind):
    if not provider:
        return '找不到供应商'
    if not provider.enabled:
        return '供应商已停用'
    if not model.speech:
        return '请配置语音模型'
    if model.speech.api != 'openai':
        return '该语音协议需要由对应插件提供模型'
    return ''


def decode_audio(value):
    if not isinstance(value, str) or not value:
        raise ValueError('缺少音频内容')
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        raise ValueError('音频编码无效') from None


def audio_format(audio):
    if len(audio) > 44 and audio.startswith(b'RIFF') and audio[8:12] == b'WAVE':
        return 'wav'
    if len(audio) > 10 and (audio.startswith(b'ID3') or audio[0] == 0xff and audio[1] & 0xe0 == 0xe0):
        return 'mp3'
    return ''


def provider_error(status):
    if status in (401, 403):
        reason = '请检查供应商密钥和该模型的使用权限'
    elif status == 402:
        reason = '请检查供应商额度'
    elif status == 404:
        reason = '请核对模型 ID、API 地址和语音协议'
    elif status == 429:
        reason = '供应商限流或额度不足'
    elif status == 400 or status == 422:
        reason = '供应商拒绝了参数，请核对协议、音色或音频格式'
    elif status >= 500:
        reason = '供应商暂时不可用'
    else:
        reason = '请求未成功'
    return f'语音请求失败（HTTP {status}）。{reason}'


async def request(client, provider, path, **options):
    headers = {'Authorization': 'Bearer ' + provider.api_key} if provider.api_key else {}
    try:
        async with asyncio.timeout(95):
            response = await client.post(provider.api_base + path, headers=headers, follow_redirects=False,
                                         timeout=httpx.Timeout(80, connect=10), **options)
    except (httpx.TimeoutException, TimeoutError):
        raise RuntimeError('语音供应商请求超时') from None
    except httpx.HTTPError:
        raise RuntimeError('无法连接语音供应商，请检查 API 地址与网络') from None
    if not response.is_success:
        raise RuntimeError(provider_error(response.status_code))
    return response


async def synthesize(client, provider, model, text):
    validate_text(text)
    options = model.speech
    payload = {**model.extra_body, 'model': model.model_id, 'input': text,
               'voice': options.voice or 'alloy', 'response_format': options.format}
    if options.instruction:
        payload['instructions'] = options.instruction
    audio = (await request(client, provider, '/audio/speech', json=payload)).content
    return output_audio(audio, options.format)


def validate_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError('语音合成文本须为 1–4000 字符')


def output_audio(audio, format):
    if audio_format(audio) != format:
        raise RuntimeError(f'语音供应商没有返回有效的 {format.upper()} 音频')
    if format == 'wav':
        try:
            with wave.open(io.BytesIO(audio), 'rb') as file:
                frames = file.getnframes()
                expected = frames * file.getnchannels() * file.getsampwidth()
                if not frames or len(file.readframes(frames)) != expected:
                    raise ValueError()
        except (wave.Error, EOFError, ValueError):
            raise RuntimeError('语音供应商返回的 WAV 音频不完整') from None
    return audio, AUDIO_TYPES[format]


async def transcribe(client, provider, model, audio, filename):
    kind = audio_format(audio)
    if not kind:
        raise ValueError('请选择有效的 WAV 或 MP3 音频文件')
    mime = AUDIO_TYPES[kind]
    options = model.speech
    inputs = {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
              for key, value in model.extra_body.items()
              if key not in ('file', 'model', 'language', 'response_format') and value is not None}
    inputs.update(model=model.model_id, response_format='json')
    if options.language != 'auto':
        inputs['language'] = options.language
    name = PurePath(filename).stem[:100] if isinstance(filename, str) else ''
    response = await request(client, provider, '/audio/transcriptions',
                             files={'file': (f'{name or "sample"}.{kind}', audio, mime)}, data=inputs)
    try:
        text = response.json()['text']
    except (KeyError, TypeError, ValueError):
        raise RuntimeError('转写供应商返回格式无效') from None
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError('供应商没有返回可识别的文字，请试用包含清晰人声的音频')
    return text


ARTIFACT_URL = re.compile(r'/api/artifacts/([a-f0-9]{64})')


def read_audio(plugin, source):
    match = ARTIFACT_URL.fullmatch(source)
    try:
        if match:
            folder = plugin.runtime.config.root / 'artifacts' / match[1]
            metadata = json.loads((folder / 'metadata.json').read_text())
            if metadata['expires'] < time.time():
                raise ValueError('音频附件已过期')
            path, name = folder / 'content', metadata['name']
        else:
            path = plugin.workspace.path(source, allow_root=False)
            name = path.name
        if not path.is_file():
            raise ValueError('找不到音频文件')
        return path.read_bytes(), name
    except FileNotFoundError:
        raise ValueError('找不到音频文件或附件') from None
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        raise ValueError('无法读取音频文件或附件') from None


def publish_audio(plugin, audio, name):
    with TemporaryDirectory(prefix='sakubot-speech-') as directory:
        path = Path(directory) / name
        path.write_bytes(audio)
        return plugin.artifact(path, name)


def invocation_options(invocation):
    return invocation.metadata.setdefault('_tool_context', {})


def model_issue(runtime, provider, model, kind, invocation=None):
    owner = runtime.config.managed_owners.get(model.id)
    if not owner:
        return configuration_issue(provider, model, kind)
    if runtime.config.managed_models.get(model.id) != model:
        return '插件已更新模型，请重试'
    if not provider or not provider.enabled:
        return '供应商未启用'
    if invocation is not None and owner not in runtime.registry.authorized_plugin_ids(invocation):
        return '当前智能体不可使用该插件的语音模型'
    state = runtime.registry.availability(owner)
    if not state['available']:
        return state['reason'] or '语音插件不可用'
    if not runtime.registry.speech_handlers.get(owner, {}).get(kind):
        return '插件未提供该语音操作'
    return ''


def available_models(runtime, invocation, kind):
    settings = runtime.config.settings
    providers = {provider.id: provider for provider in settings.providers}
    return [(provider, model) for model in settings.model_entries()
            if model.enabled and getattr(model.capabilities, kind)
            and (provider := providers.get(model.provider_id))
            and not model_issue(runtime, provider, model, kind, invocation)]


def select_model(runtime, invocation, kind, identifier=''):
    if kind == 'tts' and not identifier:
        return default_tts_model(runtime, invocation)
    models = available_models(runtime, invocation, kind)
    if identifier:
        for provider, model in models:
            if model.id == identifier:
                return provider, model
        raise ValueError('指定的模型不可用，请用 speech_models 查询候选模型')
    if not models:
        raise ValueError('没有可用的语音模型，请检查模型库或所属插件')
    if len(models) > 1:
        raise ValueError('有多个可用模型，请用 speech_config 选择')
    return models[0]


def default_tts_model(runtime, invocation):
    models = available_models(runtime, None, 'tts')
    identifier = runtime.config.settings.tts_model_id
    if identifier:
        models = [entry for entry in models if entry[1].id == identifier]
        if not models:
            raise ValueError('默认 TTS 模型不可用，请在模型库检查模型或重新选择默认 TTS')
    elif not models:
        raise ValueError('没有可用的 TTS 模型，请在模型库启用一个语音合成模型')
    elif len(models) > 1:
        raise ValueError('有多个可用的 TTS 模型，请在模型库选择默认 TTS')
    provider, model = models[0]
    problem = model_issue(runtime, provider, model, 'tts', invocation)
    if problem:
        raise ValueError(problem)
    return provider, model


async def run(runtime, invocation, provider, model, kind, *inputs):
    problem = model_issue(runtime, provider, model, kind, invocation)
    if problem:
        raise ValueError(problem)
    owner = runtime.config.managed_owners.get(model.id)
    if owner:
        task = asyncio.create_task(runtime.registry.speech_handlers[owner][kind](invocation, provider, model, *inputs))
        pending = runtime.registry.inflight.setdefault(owner, set())
        pending.add(task)
        try:
            return await task
        except asyncio.CancelledError:
            if not asyncio.current_task().cancelling():
                raise RuntimeError('语音插件已停用，操作结果可能未知') from None
            raise
        finally:
            pending.discard(task)
    adapter = synthesize if kind == 'tts' else transcribe
    value = await adapter(runtime.model.client, provider, model, *inputs)
    if kind == 'tts':
        audio, _ = value
        return {'audio': audio, 'format': model.speech.format, 'model': model.model_id}
    return {'text': value, 'model': model.model_id}
