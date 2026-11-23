"""Generic speech model selection and tool entry points."""

import asyncio

from sakubot import speech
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
        identifier = args.get('model_id')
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
        provider, model = selected(runtime, invocation, 'tts', config.get('tts', ''))
        result = await speech.run(runtime, invocation, provider, model, 'tts', args['text'])
        audio, format = result.pop('audio'), result.pop('format')
        attachment = await asyncio.to_thread(speech.publish_audio, plugin, audio, 'speech.' + format)
        return {**attachment, **result, 'model_id': model.id}

    plugin.tool('speech_models', '查询可用的语音识别和合成模型。返回模型条目 ID 与管理插件。',
                object_schema(), models)
    plugin.tool('speech_config', '查询、选择或重置本轮使用的语音模型。插件模型的专属参数由其管理工具设置。',
                object_schema({
                    'kind': {'type': 'string', 'enum': list(KINDS), 'description': '合成或识别'},
                    'action': {'type': 'string', 'enum': ['get', 'set', 'reset'], 'description': '默认 get'},
                    'model_id': {**text('set 时使用 speech_models 返回的 ID'), 'minLength': 1},
                }, ('kind',)), configure)
    plugin.tool('speech_transcribe', '转写工作空间或框架附件中的 WAV 或 MP3。',
                object_schema({'audio': {**text('工作空间相对路径或框架附件 URL'), 'minLength': 1}}, ('audio',)), transcribe)
    plugin.tool('speech_synthesize', '将正文合成为音频附件。生成的附件可交给支持音频的消息工具。',
                object_schema({'text': {**text('要朗读的正文'), 'minLength': 1, 'maxLength': 4000}}, ('text',)), synthesize)
