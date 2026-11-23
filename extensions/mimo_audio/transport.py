"""MiMo chat-completions audio protocol."""

import base64
from urllib.parse import urlsplit

from sakubot import speech


def provider_issue(provider):
    if not provider or not provider.enabled:
        return '请选择已启用的 MiMo 供应商'
    try:
        url = urlsplit(provider.api_base)
        official = (url.scheme == 'https' and url.hostname == 'api.xiaomimimo.com'
                    and url.port in (None, 443) and url.path == '/v1')
    except ValueError:
        official = False
    if not official:
        return 'MiMo 供应商须使用 https://api.xiaomimimo.com/v1'
    if not provider.api_key:
        return '请为 MiMo 供应商配置 API Key'
    return ''


def audio_url(audio):
    kind = speech.audio_format(audio)
    if not kind:
        raise ValueError('请选择有效的 WAV 或 MP3 音频文件')
    return f'data:{speech.AUDIO_TYPES[kind]};base64,' + base64.b64encode(audio).decode('ascii')


async def message(client, provider, model_id, messages, **options):
    payload = {**options, 'model': model_id, 'messages': messages, 'stream': False}
    result = await speech.request(client, provider, '/chat/completions', json=payload)
    try:
        item = result.json()['choices'][0]['message']
        if not isinstance(item, dict):
            raise TypeError()
    except (IndexError, KeyError, TypeError, ValueError):
        raise RuntimeError('MiMo 返回的消息格式无效') from None
    return item


async def synthesize(client, provider, model_id, text, *, voice, format, instruction):
    speech.validate_text(text)
    messages = ([{'role': 'user', 'content': instruction}] if instruction else [])
    messages.append({'role': 'assistant', 'content': text})
    item = await message(client, provider, model_id, messages, audio={'voice': voice, 'format': format})
    try:
        audio = speech.decode_audio(item['audio']['data'])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError('MiMo 未返回有效的音频编码') from None
    return speech.output_audio(audio, format)[0]


async def transcribe(client, provider, model_id, audio, language):
    part = {'type': 'input_audio', 'input_audio': {'data': audio_url(audio)}}
    item = await message(client, provider, model_id, [{'role': 'user', 'content': [part]}],
                         asr_options={'language': language})
    text = item.get('content')
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError('MiMo 没有返回可识别的文字，请试用包含清晰人声的音频')
    return text
