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
DEFAULTS = {'tts_voice':'mimo_default','tts_instruction':'','tts_format':'wav', **{field['key']: field['default'] for field in FORM}}


class Extension(Plugin):
    name = 'mimo_audio'

    def setup(self):
        self.config = self.configure(DEFAULTS)
        self.voices = VoiceStore(self)
        self.voice_lock = asyncio.Lock()
        self.settings_form(FORM, validate=self.validate, on_saved=self.refresh_models)
        self.skill_function(self.configure_audio, name='mimo_audio_config', skill='audio', tool_exposure='internal')
        self.skill_function(self.voice, name='mimo_audio_voice', skill='audio', tool_exposure='internal')
        self.refresh_models()
        from .migration import migrate
        migrate(self)
        self.publish_voices()
        from sakubot.plugin_support import field, collection
        self.management('MiMo 音色', [collection('voices','音色', [field('name','名称',required=True),
            field('voice','预设音色',default='mimo_default'),field('voice_id','克隆样本 ID'),
            field('instruction','朗读风格','text'),field('format','格式','select',default='wav',
                options=[{'value':'wav','label':'WAV'},{'value':'mp3','label':'MP3'}]),
            field('tts_model','合成模型 ID',default=self.config['tts_model']),
            field('clone_model','克隆模型 ID',default=self.config['clone_model'])],
            columns=[field('name','名称'),field('voice','预设音色'),field('voice_id','克隆样本 ID')]),
            collection('samples','克隆样本',[field('id','ID'),field('name','名称')],create=False,edit=False,remove=False)],
            self.profiles_view,self.manage_profiles,group_id='media')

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
        self.publish_voices()

    def defaults(self, kind):
        if kind == 'asr':
            return {'language': self.config['asr_language']}
        return {'voice': self.config['tts_voice'], 'instruction': self.config['tts_instruction'],
                'format': self.config['tts_format']}

    def options(self, invocation):
        return speech.invocation_options(invocation).setdefault(self.id, {})

    def effective(self, invocation, kind):
        return {**self.defaults(kind), **self.options(invocation).get(kind, {})}

    def tts_entry_id(self):
        return self.config.get('tts_entry_id') or 'managed-mimo_audio-tts'

    def validate_profile(self, values):
        options = {**self.defaults('tts'), 'voice_id':'', 'tts_model':self.config['tts_model'],
                   'clone_model':self.config['clone_model'], **values}
        for key in ('name','voice','voice_id','instruction','tts_model','clone_model'):
            if key in options and not isinstance(options[key], str):
                raise ValueError('音色配置须为文字')
        if options['format'] not in ('wav','mp3') or not options['voice'].strip():
            raise ValueError('请填写预设音色及有效格式')
        if options.get('voice_id'):
            self.voices.get(options['voice_id'])
        if any(not options[k].strip() for k in ('tts_model','clone_model')):
            raise ValueError('模型 ID 不能为空')
        return options

    def publish_voices(self):
        entries = [{'id':v['id'],'name':v['name'],'model_id':self.tts_entry_id(),'voice_id':v['id']}
                   for v in self.config.get('voices', [])] if self.tts_entry_id() in self.runtime.config.managed_models else []
        self.manage_voices(entries)

    def profiles_view(self):
        return {'data':{'voices':self.config.get('voices', []), 'samples':self.voices.list()}}

    async def manage_profiles(self, data):
        return await self.configure_audio(None, 'tts', action='delete' if data['action']=='remove' else 'set' if data.get('key') else 'create',
                                          profile_id=data.get('key',''), **data.get('value',{}))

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

    async def synthesize(self, invocation, provider, model, text, *, voice_id=None):
        self.current_provider(provider)
        speech.validate_text(text)
        profiles = self.config.get('voices', [])
        if voice_id is None:
            if not profiles:
                raise ValueError('请先在 MiMo 插件中创建音色')
            voice_id = profiles[0]['id']
        profile = next((v for v in profiles if v['id'] == voice_id), None)
        if profile is None:
            raise ValueError('MiMo 音色不存在，请重新查询音色列表')
        options = self.validate_profile(profile)
        upstream, voice = options['tts_model'], options['voice']
        if options.get('voice_id'):
            reference = await asyncio.to_thread(self.voices.read, options['voice_id'])
            voice = await asyncio.to_thread(transport.audio_url, reference)
            self.current_provider(provider)
            upstream = options['clone_model']
        audio = await transport.synthesize(self.runtime.model.client, provider, upstream, text,
            voice=voice,format=options['format'],instruction=options['instruction'])
        return {'audio':audio,'format':options['format'],'model':upstream}

    async def configure_audio(self, invocation, kind: str, action: str = 'get', *, profile_id: str = '',
                              name: str | None = None, voice: str | None = None, voice_id: str | None = None,
                              instruction: str | None = None, format: str | None = None,
                              language: str | None = None, tts_model: str | None = None, clone_model: str | None = None):
        """管理插件自己的 MiMo 音色配置。框架只展示只读声明，不保存这些参数。

        Args:
            kind: tts 或 asr。
            action: TTS 支持 list/get/create/set/delete；ASR 支持 get/set/reset。
            profile_id: MiMo 音色配置 ID，get/set/delete 必填。
            name: 音色显示名称。
            voice: 供应商预设音色；设置时清除克隆样本选择。
            voice_id: 克隆样本 ID，空字符串使用预设。
            instruction: 此音色的朗读风格。
            format: wav 或 mp3。
            language: 本轮 ASR 识别语言 auto/zh/en。
            tts_model: 此音色合成模型 ID。
            clone_model: 此音色克隆模型 ID。
        """
        if kind == 'asr':
            if action == 'set':
                if language not in ('auto','zh','en'):
                    raise ValueError('请选择 auto/zh/en')
                self.options(invocation)['asr'] = {'language':language}
            elif action == 'reset':
                self.options(invocation).pop('asr',None)
            elif action != 'get':
                raise ValueError('ASR 支持 get/set/reset')
            return {'kind':kind, **self.effective(invocation,'asr')}
        if kind != 'tts':
            raise ValueError('请选择 tts/asr')
        profiles = list(self.config.get('voices', []))
        if action == 'list':
            return {'items':profiles}
        current = next((v for v in profiles if v['id'] == profile_id), None)
        if action != 'create' and current is None:
            raise ValueError('请提供有效 profile_id')
        if action == 'get':
            return current
        if action == 'delete':
            from sakubot.tts_voices import get
            try:
                main = get(self.runtime)
            except ValueError:
                main = None
            if main and main['model_id'] == self.tts_entry_id() and main['voice_id'] == profile_id:
                raise ValueError('请先选择其他主音色')
            profiles = [v for v in profiles if v['id'] != profile_id]
            result = {'deleted':True,'id':profile_id}
        elif action in ('create','set'):
            import uuid
            changes = {k:v for k,v in dict(name=name,voice=voice,voice_id=voice_id,instruction=instruction,
                         format=format,tts_model=tts_model,clone_model=clone_model).items() if v is not None}
            if voice is not None and voice_id is None:
                changes['voice_id'] = ''
            result = self.validate_profile({**(current or {}), **changes})
            if not result.get('name','').strip():
                raise ValueError('请填写音色名称')
            result['id'] = profile_id if action == 'set' else 'mimo-' + uuid.uuid4().hex
            profiles = [v for v in profiles if v['id'] != result['id']] + [result]
        else:
            raise ValueError('请选择 list/get/create/set/delete')
        self.config['voices'] = profiles
        self.config.save()
        self.publish_voices()
        return result

    async def voice(self, invocation, action: str = 'list', name: str = '', audio: str = '', voice_id: str = ''):
        """管理全局 MiMo 克隆样本。创建后用 mimo_audio_config 创建或修改命名音色。

        Args:
            action: list/create/delete。
            name: 样本名称。
            audio: 工作空间路径或音频附件 URL，WAV/MP3。
            voice_id: 克隆样本 ID。
        """
        if action == 'list':
            return {'items': await asyncio.to_thread(self.voices.list)}
        if action == 'create':
            if not audio.strip():
                raise ValueError('请提供参考音频')
            data, _ = await asyncio.to_thread(speech.read_audio, self, audio)
            if not speech.audio_format(data):
                raise ValueError('参考音频须为 WAV/MP3')
            return await asyncio.to_thread(self.voices.create, name, self.current_provider().id, data)
        if action == 'delete':
            async with self.voice_lock:
                refs = [v['name'] for v in self.config.get('voices', []) if v.get('voice_id') == voice_id]
                if refs:
                    raise ValueError('样本仍被音色引用：' + '、'.join(refs))
                await asyncio.to_thread(self.voices.delete, voice_id)
            return {'deleted':True,'id':voice_id}
        raise ValueError('请选择 list/create/delete')
