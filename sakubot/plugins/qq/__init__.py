import hashlib
import json
import time
from pathlib import Path

from sakubot.plugin import Plugin, object_schema, text
from sakubot.store import encode
from pydantic import ValidationError
from .config import Settings
from .onebot import OneBot
from .messages import Messages
from .receiver import Receiver
from .main_sources import MainSources
from .external_reply import ExternalReplies
from .prompt_templates import MAIN_DEFAULT, OLD_DEFAULT, SUMMARY_DEFAULT, VARIABLES


READ_ACTIONS = ["get_login_info", "get_friend_list", "get_group_list", "get_group_info",
                "get_group_member_list", "get_group_member_info", "get_stranger_info",
                ]


class Extension(MainSources, ExternalReplies, Plugin):
    
    
    name = "qq"

    def availability(self):
        settings = self.settings
        return {"available": self.client.online.is_set(), "reason": self.client.error if settings.connection_ws else "未配置连接"}

    def setup(self):
        import asyncio
        self.config_lock = asyncio.Lock()
        self.runtime.store.db.executescript("""
        CREATE TABLE IF NOT EXISTS people (
          id TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS processed_messages (
          id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL, at REAL NOT NULL, session_id TEXT NOT NULL, data TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS processed_messages_session ON processed_messages(session_id,id);
        """)
        self.runtime.store.execute("UPDATE people SET data=json_remove(data,'$.is_owner') WHERE json_type(data,'$.is_owner') IS NOT NULL")
        self.config_path = self.data_dir / 'config.json'
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path = self.runtime.config.root / 'plugin_data' / 'legacy_message_processing.json'
        if legacy_path.exists():
            legacy = json.loads(legacy_path.read_text(encoding='utf-8'))
            saved = json.loads(self.config_path.read_text(encoding='utf-8')) if self.config_path.exists() else {}
            if isinstance(legacy, dict) and isinstance(saved, dict):
                for key in ('image_model_id', 'speech_recognition'):
                    if key in legacy and key not in saved:
                        saved[key] = legacy[key]
                self.runtime.config.atomic(self.config_path, json.dumps(saved, ensure_ascii=False, indent=2) + '\n')
                legacy_path.unlink()
        saved = json.loads(self.config_path.read_text()) if self.config_path.exists() else {}
        if 'external_prompt' not in saved:
            old = self.runtime.store.kv_get('qq:external_reply', {}).get('requirements', {})
            prompt = old.get('prompt', MAIN_DEFAULT)
            saved['external_prompt'] = MAIN_DEFAULT if prompt == OLD_DEFAULT else prompt
            saved['external_prompt_mode'] = old.get('mode', 'temporary')
            self.runtime.config.atomic(self.config_path, json.dumps(saved, ensure_ascii=False, indent=2) + '\n')
        self.settings = Settings.model_validate(saved)
        if 'main_sessions' not in saved:
            self.runtime.config.atomic(self.config_path, self.settings.model_dump_json(indent=2) + '\n')
        self.declared_main_targets = set()
        self.messages = Messages(self)
        self.receiver = Receiver(self)
        self.client = OneBot(self)
        self.page('manage', 'QQ', Path(__file__).parent / 'web' / 'dist', icon='connection', order=15,
            aliases=('/qq', '/connection', '/people', '/extensions/qq/connection', '/extensions/qq/people', '/extensions/external_reply/manage'), group_id='conversation')
        self.api('config', self.get_config)
        self.api('config', self.save_config, methods=('POST',))
        self.api('prompt-defaults', self.prompt_defaults)
        self.api('status', self.status)
        self.api('image-models', self.image_models)
        self.delivery_adapter('message', self.deliver, accepts=self.accepts_target, timeout=None)
        self.migrate_reply_conflicts()
        self.setup_replies()

        self.sync_main_sources()
        self.api("people", self.people_records)
        self.skill_handler('people_lookup', '通过 QQ ID 或昵称检索曾见过的人，返回稳定 ID、昵称和群名片。同名需区分 ID。',
            {'type': 'object', 'properties': {'query': {'type': 'string', 'description': 'QQ ID、昵称或历史群名片的检索词；同名必须按稳定 QQ ID 区分'}}, 'required': ['query'], 'additionalProperties': False}, self.people_lookup, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_send", "向指定 QQ 私聊或群聊发消息。默认本轮来源会话；主人的固定私聊可填 owner。发到已声明主会话源的相同最终文本不会重复投递到该源；其他源仍可接收。",
                  {'type': 'object', 'properties': {'target': {'type': 'string', 'description': 'owner、main、private:QQ号、group:群号；留空使用本轮来源，main 使用当前 QQ 主会话源'}, 'text': {'type': 'string', 'description': '要发送的文字'}, 'segments': {'type': 'array', 'items': {'type': 'object', 'properties': {'type': {'type': 'string', 'description': '消息段类型，例如 text/image/at'}, 'data': {'type': 'object', 'additionalProperties': True, 'description': '按段类型定义的数据，例如 text.text、at.qq'}}, 'required': ['type', 'data'], 'additionalProperties': True, 'description': '一个列表元素；OneBot 消息段数组；每项包含 type 和按消息类型变化的 data，例如 type=text 时 data.text 为文字'}, 'maxItems': 30, 'description': 'OneBot 消息段数组；每项包含 type 和按消息类型变化的 data，例如 type=text 时 data.text 为文字'}}, 'required': [], 'additionalProperties': False},
                  self.send, skill='messaging', tool_exposure='deferred')
        self.skill_handler('qq_send_voice', '将文字用框架音色合成为 QQ 语音并发送。target 与 qq_send 相同；省略音色使用当前主音色，可用 speech_voices 查询音色条目 ID。只发送语音，不额外发送正文；成功后不要重复发送同一内容。',
                  object_schema({
                      'text': {**text('要朗读并发送的正文'), 'minLength': 1, 'maxLength': 4000},
                      'voice_id': text('可选框架音色条目 ID，省略使用当前主音色'),
                      'target': text('owner、main、private:QQ号、group:群号；省略与 qq_send 相同，使用本轮来源'),
                  }, ('text',)), self.send_voice, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_read", "查询当前 OneBot 协议端的 QQ 资料。按真实 ID 识别人，不用昵称作为身份；params 使用对应 OneBot 接口参数。",
                  {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['get_login_info', 'get_friend_list', 'get_group_list', 'get_group_info', 'get_group_member_list', 'get_group_member_info', 'get_stranger_info'], 'description': '只读 OneBot 动作名称，必须来自枚举'}, 'params': {'type': 'object', 'additionalProperties': True, 'description': '所选 OneBot 动作的原生参数对象，例如 group_id/user_id；按 qq_api 文档填写'}}, 'required': ['action'], 'additionalProperties': False},
                  self.read, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_action", "操作 Agent 自己的 QQ 账号，调用当前协议端的 OneBot 接口。action/params 必须来自 qq_api 或已知接口；结果未知不自动重试，普通发送优先 qq_send。",
                  {'type': 'object', 'properties': {'action': {'type': 'string', 'description': '当前协议端的 OneBot action 名称'}, 'params': {'type': 'object', 'additionalProperties': True, 'description': '所选 OneBot 动作的原生参数对象，具体结构查当前 NapCat/SnowLuma 文档，不包含认证令牌'}}, 'required': ['action'], 'additionalProperties': False}, self.action, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_recent", "按需查询归档的 QQ 消息，可指定群聊或私聊。归档消息不会自动加入主上下文。返回人员 ID、昵称和引用等元数据。",
                  {'type': 'object', 'properties': {'target': {'type': 'string', 'description': '可选 private:QQ号 或 group:群号'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'description': '最多返回的已归档 QQ 消息条数，默认30，范围1至100'}}, 'required': [], 'additionalProperties': False},
                  self.recent, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_notices", "按需查询归档的 QQ 通知和好友、加群请求，可获取处理请求所需的 flag。不会自动加入主上下文。",
                  {'type': 'object', 'properties': {'before': {'type': 'integer', 'minimum': 1, 'description': '上一页 next_before 的本地通知 ID，首次省略'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'description': '最多返回的通知条数，默认30'}}, 'required': [], 'additionalProperties': False}, self.notices, skill='messaging', tool_exposure='deferred')
        self.skill_handler("qq_api", "返回 QQ 原生 API 文档入口及常用参数说明。用于选择正确的账号操作接口。",
                  {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}, self.api_documentation, skill='messaging', tool_exposure='deferred')

    async def start(self):
        self.isolate_archives()
        # Retire work queued by the removed built-in group routing feature.
        self.runtime.store.execute("UPDATE events SET status='recorded' WHERE source='qq' AND status='routing'")
        self.background(self.receiver.run())
        self.connection_job = None
        if self.settings.connection_ws:
            self.connection_job = self.background(self.client.run())

    async def stop(self):
        await self.messages.stop()
        await super().stop()

    def isolate_archives(self):
        # Retain historical audit rows while removing accidental main-context entries.
        changed = self.runtime.store.execute("""UPDATE events
            SET meta=json_set(meta,'$.exclude_context',json('true'),'$.exclude_main',json('true'))
            WHERE (source='qq-notice'
              OR (source='qq' AND json_extract(meta,'$.exclude_main')=1)
              OR (source='agent' AND json_extract(meta,'$.delivery') IS NOT NULL AND json_extract(meta,'$.conversation_source') IS NULL AND target!=?))
              AND (coalesce(json_extract(meta,'$.exclude_context'),0)=0
                OR coalesce(json_extract(meta,'$.exclude_main'),0)=0)""",
            ('private:' + self.settings.owner_id,)).rowcount
        if changed:
            # Rebuild history from eligible events after the last explicit clear.
            # A previous LLM summary cannot be selectively scrubbed reliably.
            boundary = self.runtime.chat.boundary()
            self.runtime.store.kv_set('agent:main-summary', {'cutoff': boundary['cutoff'], 'text': ''})
            self.runtime.store.log('info', self.id, 'context.archives.isolated', data={'records': changed})

    @staticmethod
    def accepts_target(target):
        try:
            OneBot.target_params(target)
            return True
        except ValueError:
            return False

    async def deliver(self, packet):
        return await self.send_part(packet['target'], packet)

    async def status(self, request):
        return {'online': self.client.online.is_set(), 'self_id': self.client.self_id, 'nickname': self.client.nickname,
            'error': self.client.error, 'retry_at': self.client.retry_at}

    async def image_models(self, request):
        settings = self.runtime.config.settings
        return [{'id': model.id, 'name': model.name or model.model_id} for model in settings.models
            if model.enabled and model.capabilities.text and model.capabilities.image
            and any(provider.id == model.provider_id and provider.enabled for provider in settings.providers)]

    async def get_config(self, request):
        values = self.settings.model_dump()
        for name in ('napcat_token', 'snowluma_token'):
            values[name + '_configured'] = bool(values.pop(name))
        return values

    async def prompt_defaults(self, request):
        return {'main': MAIN_DEFAULT, 'summary': SUMMARY_DEFAULT, 'variables': list(VARIABLES)}

    async def save_config(self, request):
        import asyncio
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError('配置格式不正确')
        for name in ('external_prompt', 'external_prompt_mode'):
            data.setdefault(name, getattr(self.settings, name))
        for name in ('napcat_token', 'snowluma_token'):
            if not data.get(name):
                data[name] = getattr(self.settings, name)
        try:
            settings = Settings.model_validate(data)
        except ValidationError as exc:
            reason = exc.errors(include_input=False)[0]['msg'].removeprefix('Value error, ')
            raise ValueError('配置无效：' + reason) from None
        if settings.image_model_id and settings.image_model_id != self.settings.image_model_id:
            _, model = self.runtime.config.settings.selected_model(model_id=settings.image_model_id)
            if not model or not model.capabilities.image:
                raise ValueError('请选择支持图片的已启用模型')
        # Reconfigure only this connection; do not reload the plugin or framework.
        async with self.config_lock:
            self.reject_reply_conflicts(settings)
            self.runtime.config.atomic(self.config_path, settings.model_dump_json(indent=2) + '\n')
            reconnect = any(getattr(settings, key) != getattr(self.settings, key) for key in ('backend', 'connection_ws', 'connection_token'))
            if reconnect and self.connection_job:
                self.connection_job.cancel()
                await asyncio.gather(self.connection_job, return_exceptions=True)
                if self.connection_job in self.jobs:
                    self.jobs.remove(self.connection_job)
            self.settings = settings
            self.sync_main_sources()
            if reconnect:
                self.connection_job = None
                if settings.connection_ws:
                    self.connection_job = self.background(self.client.run())
            self.client.changed()
        return await self.get_config(request)

    async def main_response(self, packet, *, target):
        return await self.send_part(target, packet)

    async def main_tool_event(self, packet, *, target):
        event = packet.get('event')
        if event not in ('tool.started', 'compression.started', 'compression.completed', 'compression.failed'):
            return
        message = ('🔨函数调用：' + str(packet.get('name', ''))) if event == 'tool.started' else {'compression.started': '🗜️ 正在压缩上下文', 'compression.completed': '🗜️ 上下文压缩完成', 'compression.failed': '⚠️ 上下文压缩失败'}[event]
        identifier = 'qq:tool:' + str(packet['run_id']) + ':' + str(packet.get('call_id') or packet.get('compression_id')) + ':' + event + ':' + target
        params = {**OneBot.target_params(target), 'message': [{'type': 'text', 'data': {'text': message}}]}
        async with self.client.target_lock(target):
            return await self.client.action('send_msg', params, identifier, target, message)

    async def send_part(self, target, packet):
        from sakubot.artifacts import media_url
        packet = {**packet, 'url': media_url(packet.get('url', ''))}
        kind = packet['type']
        if kind == 'text':
            return await self.client.send(target, packet['text'], packet['delivery_id'] + ':qq')
        if kind == 'file':
            params = OneBot.target_params(target)
            action = 'upload_group_file' if 'group_id' in params else 'upload_private_file'
            async with self.client.target_lock(target):
                return await self.client.action(action,
                    {**params, 'file': packet['url'],
                     'name': packet.get('name') or 'file'}, packet['delivery_id'] + ':qq', target)
        segment = {'type': 'record' if kind == 'audio' else kind, 'data': {'file': packet['url']}}
        return await self.client.send(target, '', packet['delivery_id'] + ':qq', [segment])

    async def people_lookup(self, inv, args) :
        query = args['query'].casefold()
        return [row['data'] for row in self.runtime.store.list_records('people') if query in str(row['data']).casefold()][:50]

    async def people_records(self, request):
        return self.runtime.store.list_records("people")

    def send_target(self, inv, supplied=None):
        target = supplied or inv.target
        if target == 'owner':
            target = self.client.owner_target()
        elif target == 'main':
            target = self.default_main_target(inv if not supplied else None)
        return target

    async def send_voice(self, inv, args):
        import asyncio
        from sakubot.speech import publish_audio
        from sakubot.artifacts import media_url

        target = self.send_target(inv, args.get('target'))
        OneBot.target_params(target)
        if not self.client.online.is_set():
            raise ValueError('QQ 未连接，未进行语音合成')
        rendered = await self.synthesize_speech(inv, args['text'], voice_id=args.get('voice_id', ''))
        artifact = await asyncio.to_thread(publish_audio, self, rendered['audio'], 'speech.' + rendered['format'])
        # qq_send records the spoken text for history/deduplication; its explicit
        # record segment takes precedence over text in the OneBot send payload.
        result = await self.send(inv, {'target':target, 'text':args['text'],
            'segments':[{'type':'record', 'data':{'file':media_url(artifact['url'])}}]})
        return {'target':target, 'voice_id':rendered['voice_id'], 'result':result}

    async def send(self, inv, args):
        target = self.send_target(inv, args.get('target'))
        segments = args.get("segments")
        content = args.get("text", "")
        if not content.strip() and not segments:
            raise ValueError("消息不能为空")
        result = await self.client.send(target, content, inv.run_id + ":" + inv.call_id, segments)
        source = self.id + '.' + self.source_identifier(target)
        if target in self.declared_main_targets:
            inv.metadata.setdefault('sent_source_texts', {}).setdefault(source, []).append(content)
        archived = inv.agent_id != 'main' or target not in self.declared_main_targets
        self.runtime.store.event("context", "agent", content or "[消息附件]", target=target,
                                meta={"role": "assistant", "run_id": inv.run_id, "delivery": inv.run_id + ":" + inv.call_id, "source_label": "QQ",
                                      "exclude_context": archived, "exclude_main": archived,
                                      **({"conversation_source": source} if not archived else {})})
        return result

    async def read(self, inv, args) :
        return await self.client.call(args["action"], args.get("params", {}))

    async def action(self, inv, args) :
        action = args["action"]
        if action in READ_ACTIONS:
            return await self.read(inv, args)
        if action in ("send_msg", "send_private_msg", "send_group_msg"):
            raise ValueError("发送消息请使用 qq_send，以便记录目的地和避免重复回复")
        return await self.client.action(action, args.get("params", {}), inv.run_id + ":" + inv.call_id)

    async def recent(self, inv, args) :
        target = args.get("target") or inv.target
        if target == 'owner':
            target = self.client.owner_target()
        elif target == 'main':
            target = self.default_main_target(inv if not args.get("target") else None)
        return self.messages.list(target, args.get("limit", 30))

    async def notices(self, inv, args) :
        rows = self.runtime.store.rows("""SELECT id,at,data FROM logs WHERE source='qq'
            AND event='notification.archived' AND id<? ORDER BY id DESC LIMIT ?""",
            (args.get('before') or 9223372036854775807, args.get('limit', 30)))
        return {'items': [{**row, 'data': json.loads(row['data'])} for row in rows],
                'next_before': rows[-1]['id'] if rows else None}

    async def api_documentation(self, inv, args) :
        return {"backend": self.settings.backend, "docs": "https://snowluma.github.io/zh/docs/api" if self.settings.backend == 'snowluma' else "https://napneko.github.io/api/", "read_actions": READ_ACTIONS,
                "examples": {"get_group_member_info": {"group_id": 123, "user_id": 456},
                             "get_msg": {"message_id": 123}, "set_group_ban": {"group_id": 123, "user_id": 456, "duration": 600},
                             "set_friend_add_request": {"flag": "来自request事件", "approve": True}}}
