"""Dynamic channel sources, cursor migration and sender context."""
import hashlib
import re
import time
from functools import partial

from sakubot.prompt_text import fields, line

from .channel_management import ChannelManagement


class ChannelSources(ChannelManagement):
    def source_id(self, channel):
        return 'channel_' + channel

    def sync_sources(self):
        wanted = {row['id'] for row in self.config.get('channels',[]) if row['mode']!='event'}
        if self.config.get('respond_all_direct'):
            wanted.update(key for key in self.dynamic_channels if self.channel_mode(key)!='event')
        fallbacks = getattr(self, 'declared_channel_fallbacks', {})
        for channel in self.declared_channels - wanted:
            self.remove_conversation_source(self.source_id(channel))
            fallbacks.pop(channel, None)
        for channel in wanted:
            fallback = self.channel_mode(channel) == 'manual'
            if channel not in self.declared_channels or fallbacks.get(channel) != fallback:
                self.conversation_source(self.source_id(channel), 'Mattermost · ' + channel,
                    handlers={**{kind: partial(self.deliver, channel_id=channel) for kind in ('text', 'image', 'video', 'audio', 'file')},
                        'tool': partial(self.tool_event, channel_id=channel)},
                    availability=self.availability, timeout=None, fallback=fallback)
                fallbacks[channel] = fallback
        self.declared_channels = wanted
        self.declared_channel_fallbacks = fallbacks

    def cursor_for(self, channel):
        key = hashlib.sha256((self.config['base_url'].rstrip('/') + '\n' + self.bot_id + '\nchannel:' + channel).encode()).hexdigest()[:24]
        return 'cursor:' + key

    def direct_scope(self):
        return 'direct_channels:' + hashlib.sha256((self.config['base_url'].rstrip('/') + '\n' + self.bot_id).encode()).hexdigest()[:24]

    async def accept_direct_channel(self, post):
        channel = str(post.get('channel_id', ''))
        if self.channel_mode(channel)=='event':return False
        if channel in self.declared_channels:
            return True
        if not self.online or not self.config.get('respond_all_direct') or not re.fullmatch(r'[a-z0-9]{26}', channel):
            return False
        try:
            info = await self.mattermost_api('GET', 'api/v4/channels/' + channel)
            if info.get('type') != 'D' or info.get('delete_at'):
                return False
            await self.mattermost_api('GET', 'api/v4/channels/' + channel + '/members/' + self.bot_id)
        except Exception as exc:
            self.runtime.store.log('warning', self.id, 'mattermost.direct.discovery.failed', data={'channel_id': channel, 'error': type(exc).__name__})
            return False
        self.channel_info[channel] = info
        self.dynamic_channels.add(channel)
        self.state.set(self.direct_scope(), sorted(self.dynamic_channels))
        if self.state.get(self.cursor_for(channel)) is None:
            self.state.set(self.cursor_for(channel), int(post.get('create_at') or time.time() * 1000))
        self.sync_sources()
        self.runtime.store.log('info', self.id, 'mattermost.direct.discovered', data={'channel_id': channel})
        return True

    async def prepare_channels(self):
        legacy = self.config.get('legacy_owner', '')
        if legacy and not self.configured_channels():
            key = legacy.lstrip('@')
            try:
                user = await self.mattermost_api('GET', 'api/v4/users/' + key) if len(key) == 26 else await self.mattermost_api('GET', 'api/v4/users/username/' + key)
            except RuntimeError as exc:
                if str(exc) != 'Mattermost API HTTP 404' or len(key) != 26:
                    raise
                user = await self.mattermost_api('GET', 'api/v4/users/username/' + key)
            direct = await self.mattermost_api('POST', 'api/v4/channels/direct', json=[self.bot_id, user['id']])
            channel = direct['id']
            old = 'cursor:' + hashlib.sha256((self.config['base_url'].rstrip('/') + '\n' + self.bot_id + '\n' + user['id']).encode()).hexdigest()[:24]
            self.state.set(self.cursor_for(channel), self.state.get(old, int(time.time() * 1000)))
            self.config.update(channels=[{'id':channel,'mode':'manual'}], legacy_owner='')
            self.config.save()
            old_source, new_source = self.id + '.owner', self.id + '.' + self.source_id(channel)
            self.runtime.conversation.migrate_source(old_source, new_source)
            settings = self.runtime.config.settings.conversation
            if old_source in settings.targets:
                settings.targets = [new_source if key == old_source else key for key in settings.targets]
                self.runtime.config.save(self.runtime.config.settings)
        self.channel_info = {}
        self.dynamic_channels = set(self.state.get(self.direct_scope(), [])) if self.config.get('respond_all_direct') else set()
        for channel in set(self.configured_channels()) | self.dynamic_channels:
            try:
                info = await self.mattermost_api('GET', 'api/v4/channels/' + channel)
                await self.mattermost_api('GET', 'api/v4/channels/' + channel + '/members/' + self.bot_id)
            except RuntimeError:
                if channel in self.configured_channels():
                    raise
                self.dynamic_channels.discard(channel)
                continue
            if info.get('delete_at') or (channel not in self.configured_channels() and info.get('type') != 'D'):
                if channel in self.configured_channels():
                    raise ValueError('生效频道已归档：' + channel)
                self.dynamic_channels.discard(channel)
                continue
            self.channel_info[channel] = info
            key = self.cursor_for(channel)
            if self.state.get(key) is None:
                self.state.set(key, int(time.time() * 1000))
        self.sync_sources()

    async def sender_context(self, post):
        sender = post['user_id']
        try:
            user = await self.mattermost_api('GET', 'api/v4/users/' + sender)
        except Exception:
            user = {}
        channel = post['channel_id']
        info = self.channel_info.get(channel, {})
        name = str(user.get('username') or sender)
        details = {'channel_id': channel, 'channel_name': info.get('display_name') or info.get('name') or channel,
            'user_id': sender, 'username': name, 'nickname': user.get('nickname', ''),
            'display_name': ' '.join(filter(None, [user.get('first_name'), user.get('last_name')]))}
        channel_name = self.channel_name(channel) if info.get('type') not in ('D', 'G') else (
            '私聊' if info['type'] == 'D' else '多人私聊'
        )
        sender_name = line(details['nickname'] or details['display_name'] or user.get('username') or '未取得名称的发送者')
        from sakubot.message_tail import section
        tail = [section('source', [('session', '会话', 'Mattermost · ' + line(channel_name)[:100]),
                                   ('sender', '发送者', sender_name[:120])], source='mattermost',
                        identities={'session': channel, 'sender': sender})]
        return name, details, tail


    def default_channel(self):
        current = self.runtime.store.kv_get('conversation.current', '')
        prefix = self.id + '.channel_'
        channel = current[len(prefix):] if current.startswith(prefix) else ''
        if channel in self.declared_channels:
            return channel
        if len(self.declared_channels) == 1:
            return next(iter(self.declared_channels))
        raise ValueError('请明确指定频道 ID')
