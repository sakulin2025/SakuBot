"""MiMo provider settings, speech adapters and private voice references."""

import asyncio
import json
from pathlib import Path

from sakubot import speech
from sakubot.config import ModelConfig
from sakubot.plugin import Plugin

from . import transport
from .voices import VoiceStore


FORM = json.loads(Path(__file__).with_name('plugin.json').read_text())['settings']['fields']
DEFAULTS = {field['key']: field['default'] for field in FORM}


class Extension(Plugin):
    name = 'mimo_audio'

    def setup(self):
        self.config = self.configure(DEFAULTS)
        self.voices = VoiceStore(self)
        self.voice_lock = asyncio.Lock()
        self.settings_form(FORM, validate=self.validate, on_saved=self.refresh_models)
        self.function(self.configure_audio, name='mimo_audio_config')
        self.function(self.voice, name='mimo_audio_voice')
        self.refresh_models()

    def provider(self, identifier):
        return next((item for item in self.runtime.config.settings.providers if item.id == identifier), None)

    def validate(self, values):
        problem = transport.provider_issue(self.provider(values['provider_id']))
        if problem:
            raise ValueError(problem)

    def availability(self):
        problem = transport.provider_issue(self.provider(self.config['provider_id']))
        return {'available': not problem, 'reason': problem}

    def refresh_models(self):
        provider_id = self.config['provider_id']
        entries = []
        if self.provider(provider_id):
            for kind, name in [('asr', 'MiMo 语音识别'), ('tts', 'MiMo 语音合成')]:
                entries.append(ModelConfig(
                    id=self.config.get(kind + '_entry_id') or 'managed-mimo_audio-' + kind,
                    provider_id=provider_id, model_id=self.config[kind + '_model'], name=name,
                    capabilities={'text': False, 'tools': False, kind: True},
                    speech={'api': 'plugin', **self.defaults(kind)},
                ))
        self.manage_models(entries, asr=self.transcribe, tts=self.synthesize)

    def defaults(self, kind):
        if kind == 'asr':
            return {'language': self.config['asr_language']}
        return {'voice': self.config['tts_voice'], 'instruction': self.config['tts_instruction'],
                'format': self.config['tts_format']}

    def options(self, invocation):
        return speech.invocation_options(invocation).setdefault(self.id, {})

    def effective(self, invocation, kind):
        options = self.defaults(kind)
        if kind == 'tts':
            options.update(self.state.get(self.voice_key(invocation), {}))
        options.update(self.options(invocation).get(kind, {}))
        return options

    def voice_key(self, invocation):
        return 'voice-default:' + self.owner(invocation)

    def owner(self, invocation):
        return self.runtime.agents.source_of(invocation.agent_id) or invocation.agent_id

    def current_provider(self, expected=None):
        provider = self.provider(self.config['provider_id'])
        problem = transport.provider_issue(provider)
        if problem:
            raise ValueError(problem)
        if expected is not None and provider != expected:
            raise ValueError('MiMo 供应商设置已变化，请重试')
        return provider

    async def transcribe(self, invocation, provider, model, audio, filename):
        self.current_provider(provider)
        options = self.effective(invocation, 'asr')
        result = await transport.transcribe(self.runtime.model.client, provider, model.model_id, audio,
                                            options['language'])
        return {'text': result, 'model': model.model_id}

    async def synthesize(self, invocation, provider, model, text):
        self.current_provider(provider)
        speech.validate_text(text)
        options = self.effective(invocation, 'tts')
        voice_id = options.get('voice_id')
        upstream, voice = model.model_id, options['voice']
        if voice_id:
            reference = await asyncio.to_thread(self.voices.read, self.owner(invocation), voice_id)
            voice = await asyncio.to_thread(transport.audio_url, reference)
            self.current_provider(provider)
            if self.runtime.config.managed_models.get(model.id) != model:
                raise ValueError('MiMo 模型设置已变化，请重试')
            upstream = self.config['clone_model']
        audio = await transport.synthesize(self.runtime.model.client, provider, upstream, text,
                                           voice=voice, format=options['format'], instruction=options['instruction'])
        return {'audio': audio, 'format': options['format'], 'model': upstream,
                **({'voice_id': voice_id} if voice_id else {})}

    async def configure_audio(self, invocation, kind: str, action: str = 'get', *, voice: str | None = None,
                              voice_id: str | None = None, instruction: str | None = None,
                              format: str | None = None, language: str | None = None, temporary: bool = False):
        """查询、设置或重置 MiMo 参数。设置预设或克隆音色时默认保存为当前 Agent 的长期音色。使用 speech_config 选择模型，再用 speech_synthesize 或 speech_transcribe 执行。

        Args:
            kind(string): tts 或 asr。
            action(string): get 查询当前生效的参数、set 设置、reset 恢复插件默认值。
            voice(string): 供应商预设音色，设置后切换为预设音色。
            voice_id(string): mimo_audio_voice 返回的克隆音色 ID。空字符串切回预设音色。
            instruction(string): 合成的语气和表达要求，空字符串清除。
            format(string): 合成输出 wav 或 mp3。
            language(string): 转写语言 auto、zh 或 en。
            temporary(boolean): TTS 可设为 true，仅改本轮音色或仅重置本轮覆盖。风格、格式和识别语言始终只影响本轮。
        """
        if kind not in ('tts', 'asr') or action not in ('get', 'set', 'reset'):
            raise ValueError('请选择 tts/asr 和 get/set/reset')
        tts = {'voice': voice, 'voice_id': voice_id, 'instruction': instruction, 'format': format}
        if (kind == 'asr' and any(value is not None for value in tts.values())
                or kind == 'tts' and language is not None):
            raise ValueError('请提供所选能力的配置参数')
        changes = {key: value for key, value in (tts if kind == 'tts' else {'language': language}).items()
                   if value is not None}
        if action != 'set' and changes:
            raise ValueError('调整参数时请使用 set')
        options = self.options(invocation)
        if action == 'reset':
            options.pop(kind, None)
            if kind == 'tts' and not temporary:
                self.state.set(self.voice_key(invocation), {})
        elif action == 'set':
            if not changes:
                raise ValueError('请提供要修改的参数')
            if language is not None and language not in ('auto', 'zh', 'en'):
                raise ValueError('识别语言须为 auto、zh 或 en')
            if format is not None and format not in speech.AUDIO_TYPES:
                raise ValueError('音频格式须为 wav 或 mp3')
            if instruction is not None and len(instruction) > 2000:
                raise ValueError('表达要求最多 2000 字符')
            if voice is not None:
                if voice_id or not voice.strip() or len(voice) > 100:
                    raise ValueError('请选择一个预设音色或克隆音色')
                changes.update(voice=voice.strip(), voice_id='')
            overrides = options.setdefault(kind, {})
            if voice is not None or voice_id is not None:
                async with self.voice_lock:
                    if voice_id:
                        await asyncio.to_thread(self.voices.get, self.owner(invocation), voice_id)
                    if not temporary:
                        selected = {key: changes[key] for key in ('voice', 'voice_id') if changes.get(key)}
                        self.state.set(self.voice_key(invocation), selected)
                        for key in ('voice', 'voice_id'):
                            changes.pop(key, None)
                            overrides.pop(key, None)
                    elif voice is None:
                        overrides.pop('voice', None)
            overrides.update(changes)
        result = self.effective(invocation, kind)
        if kind == 'tts' and result.get('voice_id'):
            result.pop('voice', None)
        return {'kind': kind, **result}

    async def voice(self, invocation, action: str = 'list', name: str = '', audio: str = '', voice_id: str = ''):
        """管理当前 Agent 的 MiMo 克隆音色。使用有权复用的语音样本。创建后用 mimo_audio_config 选择音色。

        Args:
            action(string): list 列出、create 创建、delete 删除。
            name(string): create 时提供音色名称。
            audio(string): create 时提供工作空间相对路径或框架附件 URL，支持 WAV、MP3。
            voice_id(string): delete 时提供 list 返回的音色 ID。
        """
        owner = self.owner(invocation)
        if action == 'list':
            return {'items': await asyncio.to_thread(self.voices.list, owner)}
        if action == 'create':
            if not audio.strip():
                raise ValueError('请提供参考音频')
            data, _ = await asyncio.to_thread(speech.read_audio, self, audio)
            if not speech.audio_format(data):
                raise ValueError('参考音频须为有效的 WAV 或 MP3')
            provider = self.current_provider()
            return await asyncio.to_thread(self.voices.create, owner, name, provider.id, data)
        if action == 'delete':
            async with self.voice_lock:
                await asyncio.to_thread(self.voices.delete, owner, voice_id)
                key = self.voice_key(invocation)
                if self.state.get(key, {}).get('voice_id') == voice_id:
                    self.state.set(key, {})
                tts = self.options(invocation).get('tts', {})
                if tts.get('voice_id') == voice_id:
                    tts.pop('voice_id')
            return {'deleted': True, 'id': voice_id}
        raise ValueError('请选择 list、create 或 delete')
