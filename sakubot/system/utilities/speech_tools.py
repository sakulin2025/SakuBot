"""Generic speech model selection and tool entry points."""

import asyncio

from sakubot import speech, tts_voices
from sakubot.speech import available_models as available, select_model as selected
from sakubot.plugin import object_schema, text


KINDS = ('tts', 'asr')


def model_info(runtime, model):
    return {'id': model.id, 'name': model.name or model.model_id, 'model': model.model_id,
            'managed_by': runtime.config.managed_owners.get(model.id, '')}


def register(plugin):
    runtime = plugin.runtime

    async def models(invocation, args):
        return {kind: [model_info(runtime, model) for _, model in available(runtime, invocation, kind)]
                for kind in KINDS}

    async def configure(invocation, args):
        action, kind = args.get('action', 'get'), args['kind']
        config = speech.invocation_options(invocation).setdefault('_speech_config', {})
        identifier = args.get('voice_id') if kind == 'tts' else args.get('model_id')
        if kind == 'tts':
            if args.get('model_id') is not None:
                raise ValueError('TTS 请使用 voice_id 选择音色')
            if action == 'set':
                if not identifier:
                    raise ValueError('请提供 speech_voices 返回的音色 ID')
                tts_voices.resolve(runtime, invocation, identifier)
                config['tts_voice'] = identifier
            elif action == 'reset':
                config.pop('tts_voice', None)
            row, _, _ = tts_voices.resolve(runtime, invocation, config.get('tts_voice', ''))
            return {'kind':kind,'state':'ready', **row}
        if action == 'set':
            if not identifier:
                raise ValueError('请提供 speech_models 返回的模型条目 ID')
            _, model = selected(runtime, invocation, kind, identifier)
            config[kind] = model.id
        else:
            if identifier is not None:
                raise ValueError('设置模型时请使用 set')
            if action == 'reset':
                config.pop(kind, None)
            try:
                _, model = selected(runtime, invocation, kind, config.get(kind, ''))
            except ValueError as exc:
                return {'kind': kind, 'state': 'needs_configuration', 'message': str(exc)}
        return {'kind': kind, 'state': 'ready', **model_info(runtime, model)}

    async def transcribe(invocation, args):
        config = speech.invocation_options(invocation).get('_speech_config', {})
        audio, name = await asyncio.to_thread(speech.read_audio, plugin, args['audio'])
        provider, model = selected(runtime, invocation, 'asr', config.get('asr', ''))
        result = await speech.run(runtime, invocation, provider, model, 'asr', audio, name)
        return {**result, 'model_id': model.id}

    async def synthesize(invocation, args):
        config = speech.invocation_options(invocation).get('_speech_config', {})
        result = await tts_voices.synthesize(runtime, invocation, args['text'], args.get('voice_id') or config.get('tts_voice', ''))
        audio, format = result.pop('audio'), result.pop('format')
        attachment = await asyncio.to_thread(speech.publish_audio, plugin, audio, 'speech.' + format)
        return {**attachment, **result}

    async def voices(invocation, args):
        return {'items': tts_voices.listing(runtime, invocation), 'main_voice_id':tts_voices.catalog(runtime)['main_voice_id']}

    plugin.skill_handler('speech_voices', '查询框架音色列表、主音色选择及自管理来源。', object_schema(), voices, skill='basics', tool_exposure='internal')
    plugin.skill_handler('speech_models', '查询可用的语音识别和合成模型。返回模型条目 ID 与管理插件。',
                object_schema(), models, skill='basics', tool_exposure='internal')
    plugin.skill_handler('speech_config', '查询、选择或重置本轮语音配置。TTS 选择 voice_id，ASR 选择 model_id。',
                object_schema({
                    'kind': {'type': 'string', 'enum': list(KINDS), 'description': '合成或识别'},
                    'action': {'type': 'string', 'enum': ['get', 'set', 'reset'], 'description': '默认 get'},
                    'model_id': {**text('ASR 模型 ID'), 'minLength': 1},
                    'voice_id': {**text('TTS 使用 speech_voices 返回的 ID'), 'minLength': 1},
                }, ('kind',)), configure, skill='basics', tool_exposure='internal')
    plugin.skill_handler('speech_transcribe', '转写工作空间或框架附件中的 WAV 或 MP3。',
                object_schema({'audio': {**text('工作空间相对路径或框架附件 URL'), 'minLength': 1}}, ('audio',)), transcribe, skill='basics', tool_exposure='internal')
    plugin.skill_handler('speech_synthesize', '将正文合成为音频附件。生成的附件可交给支持音频的消息工具。',
                object_schema({'text': {**text('要朗读的正文'), 'minLength': 1, 'maxLength': 4000}, 'voice_id': text('音色 ID；省略使用本轮选择或主音色')}, ('text',)), synthesize, skill='basics', tool_exposure='internal')
