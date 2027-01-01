"""Plugin-owned main conversation sources with per-wake reply routing."""
import asyncio
from difflib import SequenceMatcher
import hashlib
import inspect
import json
import re
import time
import uuid

from .store import encode


PARTS = {'text', 'image', 'video', 'file', 'audio'}
EVENTS = PARTS | {'stream', 'tool', 'lifecycle'}
BUILTIN_WEB_SOURCE = 'messaging.web'


def is_builtin_web_source(identifier):
    return identifier == BUILTIN_WEB_SOURCE


class DeliveryRejected(Exception):
    """The handler guarantees that no message was accepted by the destination."""


class Conversation:
    def __init__(self, runtime):
        self.runtime = runtime
        from .conversation_endpoint import Endpoint
        self.endpoint = Endpoint(self)
        self.sources = {}
        self.jobs = set()
        self._legacy_usage = None
        self._invalid_sources = set()
        self._pending_results = {}
        self._first_delivery_rounds = {}

    def declare(self, owner, identifier, name, handlers, availability=None, timeout=30, fallback=False,
                *, builtin=False, sink=False):
        if builtin is not False or sink is not False:
            raise ValueError('内置或空壳对话源只能由系统消息能力声明')
        return self._register_source(owner, identifier, name, handlers, availability, timeout,
                                     fallback, builtin=False, sink=False)

    def _declare_builtin_web(self, handlers, availability=None, timeout=30):
        import sys
        if sys._getframe(1).f_globals.get('__name__') != 'sakubot.system.messaging':
            raise ValueError('内置对话源只能由系统消息能力声明')
        if set(handlers) != EVENTS:
            raise ValueError('内置对话源必须支持全部接口')
        return self._register_source('messaging', 'web', '网页', handlers, availability, timeout,
                                     True, builtin=True, sink=True)

    def _register_source(self, owner, identifier, name, handlers, availability, timeout, fallback,
                         *, builtin, sink):
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,40}', identifier):
            raise ValueError('对话源 ID 无效')
        key = owner + '.' + identifier
        if (set(handlers) - EVENTS or not all(callable(fn) for fn in handlers.values())
                or type(fallback) is not bool or type(builtin) is not bool or type(sink) is not bool
                or (builtin != (key in (BUILTIN_WEB_SOURCE, 'messaging.endpoint')))
                or (sink != (key == BUILTIN_WEB_SOURCE))
                or (sink and not builtin)):
            raise ValueError('对话源接口无效')
        source = self.sources.get(key)
        if source is None:
            self.sources[key] = {'id': key, 'plugin_id': owner, 'name': str(name)[:100],
                'handlers': dict(handlers), 'availability': availability, 'timeout': timeout,
                'fallback': fallback, 'builtin': builtin, 'sink': sink,
                'queue': asyncio.Queue(maxsize=256), 'worker': None}
        else:
            source.update(name=str(name)[:100], handlers=dict(handlers), availability=availability,
                          timeout=timeout, fallback=fallback, builtin=builtin, sink=sink)
        self.runtime.registry.revision = uuid.uuid4().hex
        return key

    def remove(self, owner, identifier, *, _allow_builtin=False):
        key = owner + '.' + identifier
        if key in (BUILTIN_WEB_SOURCE, 'messaging.endpoint') and not _allow_builtin:
            raise ValueError('内置对话源不能移除')
        source = self.sources.pop(key, None)
        if source:
            if source['worker']:
                source['worker'].cancel()
            self._abandon_queue(source, 'failed')
            self.runtime.registry.revision = uuid.uuid4().hex

    def remove_owner(self, owner):
        for source in list(self.sources.values()):
            if source['plugin_id'] == owner:
                self.remove(owner, source['id'].split('.', 1)[1], _allow_builtin=True)

    def status(self, source):
        try:
            value = source['availability']() if source['availability'] else {'available': True}
            if source['id'] == 'messaging.endpoint':
                value['connection_state'] = 'connected' if value['available'] else 'disconnected'
                return value
            return {'available': bool(value.get('available', True)), 'reason': str(value.get('reason', ''))[:300]}
        except Exception:
            return {'available': False, 'reason': '状态获取失败'}

    SOURCE_LAST_USED_KEY = 'conversation.source_last_used'

    def source_usage(self):
        stored = self.runtime.store.kv_get(self.SOURCE_LAST_USED_KEY, {})
        if not isinstance(stored, dict):
            return {}
        return {key: float(at) for key, at in stored.items()
                if isinstance(key, str) and isinstance(at, (int, float)) and not isinstance(at, bool)}

    def infer_last_used_dates(self):
        usage = {}
        for row in self.runtime.store.rows("""
            SELECT source, MAX(at) AS at FROM (
                SELECT json_extract(e.meta, '$.conversation_source') AS source,
                       coalesce(r.started, e.at) AS at
                FROM events e
                LEFT JOIN runs r ON r.id = (
                    SELECT r2.id FROM runs r2
                    WHERE r2.id = json_extract(e.meta, '$.absorbed_run_id') OR r2.event_id = e.id
                    ORDER BY r2.started DESC LIMIT 1
                )
                WHERE e.kind='wake' AND e.target='main'
                  AND typeof(json_extract(e.meta, '$.conversation_source'))='text'
                  AND json_extract(e.meta, '$.conversation_source')<>''
                  AND e.status NOT IN ('pending','cancelled','expired','recorded')
                  AND (e.status IN ('running','done','failed','interrupted')
                       OR json_extract(e.meta, '$.wake_run_id') IS NOT NULL
                       OR json_extract(e.meta, '$.absorbed_run_id') IS NOT NULL)
            ) GROUP BY source
        """):
            if isinstance(row.get('at'), (int, float)) and row.get('source'):
                usage[row['source']] = float(row['at'])
        for row in self.runtime.store.rows("SELECT target AS source, MAX(at) AS at FROM deliveries WHERE status='sent' GROUP BY target"):
            if isinstance(row.get('at'), (int, float)) and row.get('source'):
                usage[row['source']] = max(usage.get(row['source'], 0.0), float(row['at']))
        return usage

    def legacy_usage(self):
        if self._legacy_usage is None:
            self._legacy_usage = self.infer_last_used_dates()
        return self._legacy_usage

    def last_used_at(self, identifier, *, usage=None, legacy=None):
        usage = self.source_usage() if usage is None else usage
        legacy = self.legacy_usage() if legacy is None else legacy
        values = [value for value in (usage.get(identifier), legacy.get(identifier))
                  if isinstance(value, (int, float))]
        return max(values) if values else None

    def touch_source(self, identifier, at=None):
        if not isinstance(identifier, str) or identifier not in self.sources:
            return
        usage = self.source_usage()
        timestamp = time.time() if at is None else float(at)
        if timestamp > usage.get(identifier, 0.0):
            usage[identifier] = timestamp
            self.runtime.store.kv_set(self.SOURCE_LAST_USED_KEY, usage)

    def catalog(self):
        current = self.runtime.store.kv_get('conversation.current', '')
        usage = self.source_usage()
        legacy = self.legacy_usage()
        return {'current': current, 'items': [{'id': source['id'], 'plugin_id': source['plugin_id'],
            'name': source['name'], 'trusted': self.is_trusted(source['id']),
            'tool_events': self.syncs_tool_events(source['id']),
            'last_used_at': self.last_used_at(source['id'], usage=usage, legacy=legacy),
            'fallback': self.is_fallback(source['id']), 'builtin': source.get('builtin') is True,
            'capabilities': list(source['handlers']), **self.status(source)}
            for source in self.sources.values()]}

    def is_builtin(self, identifier):
        source = self.sources.get(identifier)
        return bool(source and source.get('builtin') is True)

    def is_sink(self, identifier):
        source = self.sources.get(identifier)
        return bool(source and source.get('sink') is True)

    def is_trusted(self, identifier):
        return (isinstance(identifier, str) and identifier in self.sources
                and (self.is_builtin(identifier)
                     or self.runtime.config.settings.conversation_source_trust.get(identifier) is True))

    def syncs_tool_events(self, identifier):
        return (isinstance(identifier, str) and identifier in self.sources
                and (self.is_builtin(identifier)
                     or self.runtime.config.settings.conversation_source_tool_events.get(identifier) is True))

    def is_fallback(self, identifier):
        if not self.is_trusted(identifier):
            return False
        if self.is_builtin(identifier):
            return self.sources[identifier]['fallback']
        configured = getattr(self.runtime.config.settings, 'conversation_source_fallback', {})
        if isinstance(configured, dict) and identifier in configured and type(configured[identifier]) is bool:
            return configured[identifier]
        return self.sources[identifier].get('fallback') is True

    def set_trust(self, identifier, trusted, *, requester='console', run_id=''):
        if not isinstance(identifier, str) or identifier not in self.sources or type(trusted) is not bool:
            raise ValueError('对话源或信任状态无效')
        if self.is_builtin(identifier):
            raise ValueError('内置会话源固定可信，不能修改')
        settings = self.runtime.config.settings
        values = {**settings.conversation_source_trust, identifier: trusted}
        self.runtime.control.configuration.save_managed(conversation_source_trust=values)
        self.runtime.store.log('info', 'conversation', 'source.trust.changed', run_id=run_id,
            data={'source_id': identifier, 'trusted': trusted, 'requester': requester})
        self.runtime.live.publish('conversation.trust', source_id=identifier, trusted=trusted)

    def set_tool_events(self, identifier, enabled, *, requester='console', run_id=''):
        if (not isinstance(identifier, str) or identifier not in self.sources
                or 'tool' not in self.sources[identifier]['handlers'] or type(enabled) is not bool):
            raise ValueError('对话源或工具调用同步设置无效')
        if self.is_builtin(identifier):
            raise ValueError('内置会话源固定同步工具调用，不能修改')
        settings = self.runtime.config.settings
        values = {**settings.conversation_source_tool_events, identifier: enabled}
        self.runtime.control.configuration.save_managed(conversation_source_tool_events=values)
        self.runtime.store.log('info', 'conversation', 'source.tool_events.changed', run_id=run_id,
            data={'source_id': identifier, 'tool_events': enabled, 'requester': requester})
        self.runtime.live.publish('conversation.tool_events', source_id=identifier, tool_events=enabled)

    def set_fallback(self, identifier, fallback, *, requester='console', run_id=''):
        if not isinstance(identifier, str) or identifier not in self.sources or type(fallback) is not bool:
            raise ValueError('对话源或降级目标设置无效')
        if self.is_builtin(identifier):
            raise ValueError('内置会话源的降级设置不能修改')
        if fallback and not self.is_trusted(identifier):
            raise ValueError('只有信任的会话源才能作为降级目标')
        settings = self.runtime.config.settings
        values = {**getattr(settings, 'conversation_source_fallback', {}), identifier: fallback}
        self.runtime.control.configuration.save_managed(conversation_source_fallback=values)
        self.runtime.store.log('info', 'conversation', 'source.fallback.changed', run_id=run_id,
            data={'source_id': identifier, 'fallback': fallback, 'requester': requester})
        self.runtime.live.publish('conversation.fallback', source_id=identifier, fallback=fallback)

    def current_source(self):
        return self.runtime.store.kv_get('conversation.current', '')

    LAST_WAKE_SOURCE_KEY = 'conversation.last_wake_source'

    def last_wake_source(self, *, exclude_event=None):
        stored = self.runtime.store.kv_get(self.LAST_WAKE_SOURCE_KEY, None)
        if isinstance(stored, str):
            return stored
        inferred = self.infer_last_wake_source(exclude_event=exclude_event)
        return inferred if inferred else self.current_source()

    def infer_last_wake_source(self, *, exclude_event=None):
        row = self.runtime.store.one("""
            SELECT json_extract(e.meta, '$.conversation_source') AS source
            FROM events e
            LEFT JOIN runs r ON r.id = (
                SELECT r2.id FROM runs r2
                WHERE r2.id = json_extract(e.meta, '$.absorbed_run_id') OR r2.event_id = e.id
                ORDER BY r2.started DESC LIMIT 1
            )
            WHERE e.kind='wake' AND e.target='main'
              AND e.id != ? AND coalesce(json_extract(e.meta, '$.temporary_wake'), 0) = 0
              AND typeof(json_extract(e.meta, '$.conversation_source'))='text'
              AND json_extract(e.meta, '$.conversation_source')<>''
              AND e.status NOT IN ('pending','cancelled','expired','recorded')
              AND (e.status IN ('running','done','failed','interrupted')
                   OR json_extract(e.meta, '$.wake_run_id') IS NOT NULL
                   OR json_extract(e.meta, '$.absorbed_run_id') IS NOT NULL)
            ORDER BY coalesce(r.started, e.at) DESC, e.id DESC LIMIT 1
        """, (exclude_event or 0,))
        return row['source'] if row else ''

    def set_last_wake_source(self, identifier):
        if not isinstance(identifier, str) or not identifier:
            raise ValueError('对话源无效')
        self.runtime.store.kv_set(self.LAST_WAKE_SOURCE_KEY, identifier)

    def migrate_source(self, old, new):
        store = self.runtime.store
        if store.kv_get('conversation.current', '') == old:
            store.kv_set('conversation.current', new)
        stored = store.kv_get(self.LAST_WAKE_SOURCE_KEY, None)
        if stored == old:
            store.kv_set(self.LAST_WAKE_SOURCE_KEY, new)
        elif stored is None and self.infer_last_wake_source() == old:
            store.kv_set(self.LAST_WAKE_SOURCE_KEY, new)
        usage = self.source_usage()
        migrated = usage.pop(old, None)
        legacy = self.legacy_usage().get(old)
        if legacy is not None and (migrated is None or legacy > migrated):
            migrated = legacy
        if migrated is not None:
            usage[new] = max(usage.get(new, 0.0), migrated)
            store.kv_set(self.SOURCE_LAST_USED_KEY, usage)

    def select(self, identifier, *, restoring=False, touch=True):
        if not restoring and identifier not in self.sources:
            raise ValueError('对话源未声明')
        current=self.runtime.current_run
        position=current.get('_reply_location') if current else None
        if position is not None:
            position.clear()
            position.update(source_id=identifier,context={})
        self.runtime.store.kv_set('conversation.current', identifier)
        if touch:
            self.touch_source(identifier)
        self.runtime.live.publish('conversation.source', current=identifier)

    def targets(self):
        current = self.current_source()
        return [current] if current else []

    async def receive(self, owner, identifier, content, *, actor='', label='', uid=None, meta=None, wake_details=None, message_tail=None, temporary=False):
        key = owner + '.' + identifier
        if key not in self.sources:
            raise ValueError('对话源已卸载')
        if not isinstance(content, str) or not content.strip() or len(content) > 200000:
            raise ValueError('消息正文无效')
        if type(temporary) is not bool:
            raise ValueError('临时唤醒参数无效')
        # Replayed inbound packets must not move the current source again.
        uid = 'main-source:' + key + ':' + (uid or uuid.uuid4().hex)
        old = self.runtime.store.one('SELECT id,uid,kind,status FROM events WHERE uid=?', (uid,))
        if old:
            return old
        event_meta = {**(meta or {}), 'conversation_source': key, 'source_trusted_at_receive': self.is_trusted(key), 'role': 'user'}
        event_meta.pop('temporary_wake', None)
        if temporary:
            event_meta['temporary_wake'] = True
        return await self.runtime.emit('wake', owner, content, target='main', actor=actor, label=label,
            uid=uid, priority=100, meta=event_meta, wake_details=wake_details, message_tail=message_tail,
            insertion='queue' if temporary else self.runtime.config.settings.conversation.wake_insertion,
            merge='same_source' if not temporary and self.runtime.config.settings.conversation.wake_insertion == 'queue' else None)

    def publish(self, kind, *, response_id, run_id='', exclude=(), wait=False, **data):
        packet = {'type': kind, 'response_id': response_id, 'run_id': run_id, **data}
        current=self.runtime.current_run
        if '_reply_location' not in packet and current and current['id']==run_id and current.get('_reply_location') is not None:
            packet['_reply_location']=current['_reply_location']
        exclusions = set(exclude) | set(packet.pop('_exclude', []))
        position = packet.get('_reply_location')
        targets = [position['source_id']] if position is not None else self.targets()
        results = [] if wait else None
        for key in targets:
            source = self.sources.get(key)
            if not key or key in exclusions:
                continue
            if not source:
                self.record({'id': key, 'plugin_id': key.split('.')[0]}, packet, 'unavailable', '会话源未注册')
                if wait:
                    results.append('unavailable')
                continue
            if source.get('sink') is True:
                if wait:
                    results.append('sent')
                continue
            if kind == 'tool' and not self.syncs_tool_events(key):
                continue
            if key == 'messaging.endpoint' and kind == 'stream':
                continue
            if kind not in source['handlers']:
                self.record(source, packet, 'unsupported')
                if wait:
                    results.append('unsupported')
                continue
            if key == 'messaging.endpoint':
                packet = self.endpoint.freeze(packet)
            if reason := self.unavailable_reason(source, packet):
                self.record(source, packet, 'unavailable', reason)
                if wait:
                    results.append('unavailable')
                continue
            if source['queue'].full() and kind in PARTS:
                # Keep final content ahead of transient process updates under backpressure.
                retained = []
                while not source['queue'].empty():
                    queued = source['queue'].get_nowait()
                    source['queue'].task_done()
                    if queued['type'] in PARTS:
                        retained.append(queued)
                    else:
                        self._finish_token(queued.pop('_result_token', None), 'failed')
                for queued in retained:
                    source['queue'].put_nowait(queued)
            if source['queue'].full():
                self.record(source, packet, 'failed', '对话源积压已满')
                if wait:
                    results.append('failed')
                continue
            queued = {**packet, '_exclude': list(exclusions)}
            if wait:
                token = uuid.uuid4().hex
                future = asyncio.get_running_loop().create_future()
                self._pending_results[token] = future
                queued['_result_token'] = token
                results.append(future)
            source['queue'].put_nowait(queued)
            if source['worker'] is None or source['worker'].done():
                job = asyncio.create_task(self.worker(source))
                source['worker'] = job
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
        return results if wait else None

    def _finish_token(self, token, status):
        if not token:
            return
        future = self._pending_results.pop(token, None)
        if future is not None and not future.done():
            future.set_result(status)

    def _abandon_queue(self, source, status='failed'):
        while True:
            try:
                queued = source['queue'].get_nowait()
            except asyncio.QueueEmpty:
                break
            self.record(source, queued, status, '会话源已停止')
            self._finish_token(queued.pop('_result_token', None), status)
            source['queue'].task_done()

    def record(self, source, packet, status, error=''):
        # Stream/process successes remain transient; final parts have durable delivery records.
        if packet['type'] not in PARTS and status == 'sent':
            return
        if packet['type'] not in PARTS:
            if status not in ('unsupported', 'unavailable', 'superseded'):
                self.runtime.store.log('warning', source['plugin_id'], 'conversation.delivery.' + status,
                    run_id=packet['run_id'], data={'source': source['id'], 'type': packet['type'], 'error': error})
            return
        self.runtime.store.execute("INSERT INTO deliveries(id,target,text,action,params,status,error,at) VALUES (?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, source['id'], packet.get('text', ''), 'conversation.' + packet['type'],
             encode(packet), status, error, time.time()))

    async def worker(self, source):
        while True:
            packet = await source['queue'].get()
            token = packet.pop('_result_token', None)
            try:
                if self.sources.get(source['id']) is not source:
                    self.record(source, packet, 'failed', '会话源已卸载')
                    self._abandon_queue(source, 'failed')
                    self._finish_token(token, 'failed')
                    return
                await self._handle_packet(source, packet, token)
            except asyncio.CancelledError:
                self._finish_token(token, 'failed')
                raise
            except Exception as exc:
                self.record(source, packet, 'failed', type(exc).__name__)
                self._finish_token(token, 'failed')
            finally:
                source['queue'].task_done()

    def unavailable_reason(self, source, packet):
        if source['id'] == 'messaging.endpoint':
            return '' if packet.get('endpoint_channel') in self.endpoint.channels else '端点未连接'
        status = self.status(source)
        return '' if status['available'] else status.get('reason') or '会话源不可用'

    async def _handle_packet(self, source, packet, token):
        position = packet.get('_reply_location')
        if position is not None and position['source_id'] != source['id']:
            # Only a change within the originating wake can move its queued
            # replies. A later wake gets its own reply position.
            if packet['type'] in PARTS:
                self.publish(packet['type'], **{key: value for key, value in packet.items() if key != 'type'})
            self.record(source, packet, 'superseded')
            self._finish_token(token, 'superseded')
            return
        handler = source['handlers'].get(packet['type'])
        if handler is None:
            self.record(source, packet, 'unsupported')
            self._finish_token(token, 'unsupported')
            return
        if reason := self.unavailable_reason(source, packet):
            self.record(source, packet, 'unavailable', reason)
            self._finish_token(token, 'unavailable')
            return
        from .reply_location import resolve
        if packet['type'] in PARTS:
            self.touch_source(source['id'])
        packet['reply_context']=resolve(position,source['id'])
        delivery_id = uuid.uuid4().hex
        durable = packet['type'] in PARTS
        if durable:
            self.runtime.store.execute("INSERT INTO deliveries(id,target,text,action,params,status,at) VALUES (?,?,?,?,?,'sending',?)",
                (delivery_id, source['id'], packet.get('text', ''), 'conversation.' + packet['type'], encode(packet), time.time()))
        try:
            value = handler({**{key: value for key, value in packet.items() if not key.startswith('_')}, 'delivery_id': delivery_id,
                '_reply_context_resolver': lambda: resolve(position, source['id'])})
            if inspect.isawaitable(value):
                await asyncio.wait_for(value, source['timeout'])
            if durable:
                self.runtime.store.execute("UPDATE deliveries SET status='sent' WHERE id=?", (delivery_id,))
                self._invalid_sources.discard(source['id'])
            self._finish_token(token, 'sent')
        except BaseException as exc:
            if durable:
                status = 'failed' if isinstance(exc, DeliveryRejected) else 'uncertain'
                reason = str(exc).strip()[:300] if isinstance(exc, DeliveryRejected) else type(exc).__name__
                self.runtime.store.execute("UPDATE deliveries SET status=?,error=? WHERE id=?", (status, reason, delivery_id))
                self._finish_token(token, status)
            else:
                self.record(source, packet, 'failed', type(exc).__name__)
                self._finish_token(token, 'failed')
            if isinstance(exc, asyncio.CancelledError):
                raise

    @staticmethod
    def output_route(invocation=None, *, run_id='', delivery_target='', send_to_source=None):
        if invocation is not None:
            return {'run_id': invocation.run_id, 'delivery_target': invocation.metadata.get('reply_target', ''),
                    'send_to_source': invocation.send_result_to_source if send_to_source is None else send_to_source,
                    'position': invocation.metadata.get('_reply_location'),
                    'fallback_disabled': (invocation.metadata.get('_manual_source_change') is True
                        or isinstance(invocation.metadata.get('_temporary_wake'), dict))}
        return {'run_id': run_id, 'delivery_target': delivery_target,
                'send_to_source': True if send_to_source is None else send_to_source, 'position': None,
                'fallback_disabled': False}

    @staticmethod
    def ignored_text(part):
        if part.get('type') != 'text':
            return False
        text = part.get('text', '').strip()
        closing = {'(': ')', '（': '）'}.get(text[:1])
        return len(text) >= 2 and text[-1:] == closing and not any(char in text[1:-1] for char in '()（）')

    TEXT_DELIVERY_KEY = 'conversation.last_text_delivery'

    MAX_FUZZY_CHARS = 512
    MAX_TEXT_DESTINATIONS = 128

    def delivery_scope(self, route):
        if route['delivery_target']:
            destination = ['adapter', route['delivery_target']]
        else:
            position = route.get('position')
            current = self.runtime.current_run
            if position is None and current and current['id'] == route['run_id']:
                position = current.get('_reply_location')
            source = position['source_id'] if position else self.delivery_target(route)
            context = position.get('context', {}) if position else {}
            if context.get('kind') in ('mattermost_channel', 'mattermost_thread'):
                context = [context.get('channel_id'), context.get('root_id')]
            if source == 'messaging.endpoint':
                context = self.endpoint.target(route['run_id'])
            destination = ['source', source, context]
        return hashlib.sha256(json.dumps(destination, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def delivery_text(parts):
        if not parts or any(part.get('type') != 'text' for part in parts):
            return None
        return '\n'.join(part['text'].strip() for part in parts).strip()

    def text_signature(self, parts):
        text = self.delivery_text(parts)
        if text is None:
            return None
        if len(text) > self.MAX_FUZZY_CHARS:
            return {'digest': hashlib.sha256(text.encode()).hexdigest()}
        return {'text': text}

    def text_history(self):
        history = self.runtime.store.kv_get(self.TEXT_DELIVERY_KEY)
        # The legacy global record has no identifiable recipient.
        return history if isinstance(history, dict) and 'at' not in history else {}

    def remember_delivery(self, scope, signature, ids=None):
        history = self.text_history()
        history.pop(scope, None)
        if signature is not None:
            entry = {**signature, 'at': time.time()}
            if ids:
                entry['ids'] = ids
            history[scope] = entry
            while len(history) > self.MAX_TEXT_DESTINATIONS:
                history.pop(next(iter(history)))
        self.runtime.store.kv_set(self.TEXT_DELIVERY_KEY, history)

    def ignore_similar_delivery(self, scope, signature, settings):
        if signature is None:
            return False
        previous = self.text_history().get(scope)
        if not previous or not 0 <= time.time() - previous['at'] <= settings.similar_message_window_seconds:
            return False
        # Explicit targets are dispatched by a separate durable worker.
        ids = previous.get('ids')
        if ids:
            placeholders = ','.join('?' for _ in ids)
            sent = self.runtime.store.one(
                f"SELECT count(*) AS n FROM deliveries WHERE status='sent' AND id IN ({placeholders})", ids)
            if sent['n'] != len(ids):
                return False
        if 'digest' in signature:
            return signature['digest'] == previous.get('digest')
        left, right = previous.get('text', ''), signature['text']
        if left == right:
            return True
        threshold = settings.similar_message_threshold
        if (max(len(left), len(right)) > self.MAX_FUZZY_CHARS
                or 200 * min(len(left), len(right)) < threshold * (len(left) + len(right))):
            return False
        return SequenceMatcher(None, left, right, autojunk=False).ratio() * 100 >= threshold

    def _publish_parts(self, parts, response_id, route, exclude, *, wait=False):
        results = []
        for index, part in enumerate(parts):
            location = {'_reply_location': route['position']} if route['position'] is not None else {}
            values = self.publish(part['type'], response_id=response_id, run_id=route['run_id'], exclude=exclude,
                                  part_index=index, final=True, wait=wait, **location,
                                  **{key: value for key, value in part.items() if key != 'type'})
            if wait and values:
                results.extend(values)
        return results

    async def _settle(self, results):
        statuses = []
        for value in results:
            if isinstance(value, asyncio.Future):
                try:
                    statuses.append(await value)
                except Exception:
                    statuses.append('uncertain')
            else:
                statuses.append(value)
        return statuses

    @staticmethod
    def can_fallback(statuses):
        # Retry only when every part is known not to have reached the recipient.
        return bool(statuses) and all(status in ('failed', 'unsupported', 'unavailable') for status in statuses)

    def _delivery_round(self, route, response_id):
        current = self.runtime.current_run
        run_id = route.get('run_id') or ''
        if isinstance(current, dict) and (not run_id or current.get('id') == run_id):
            return current, None
        return None, run_id or ('response:' + response_id)

    def first_delivery_pending(self, route, response_id):
        current, key = self._delivery_round(route, response_id)
        if current is not None:
            return not current.get('_first_delivery_attempted')
        return key not in self._first_delivery_rounds

    def mark_first_delivery(self, route, response_id):
        current, key = self._delivery_round(route, response_id)
        if current is not None:
            current['_first_delivery_attempted'] = True
            return
        self._first_delivery_rounds[key] = True
        while len(self._first_delivery_rounds) > 256:
            self._first_delivery_rounds.pop(next(iter(self._first_delivery_rounds)))

    def delivery_target(self, route):
        position = route.get('position')
        if position is not None:
            return position.get('source_id', '')
        targets = self.targets()
        return targets[0] if targets else ''

    def fallback_disabled(self, route):
        if route.get('fallback_disabled') is True:
            return True
        current = self.runtime.current_run
        return (isinstance(current, dict)
                and (not route.get('run_id') or current.get('id') == route.get('run_id'))
                and (current.get('_manual_source_change') is True or current.get('_temporary_wake') is True))

    def fallback_candidates(self, attempted):
        usage = self.source_usage()
        legacy = self.legacy_usage()
        candidates = [key for key in self.sources
            if self.is_fallback(key) and key not in attempted and key not in self._invalid_sources]
        def order(key):
            value = self.last_used_at(key, usage=usage, legacy=legacy)
            return (not self.is_builtin(key), value is not None, value if value is not None else 0.0)
        candidates.sort(key=order, reverse=True)
        return candidates

    def switch_fallback_source(self, identifier, route):
        self.select(identifier, restoring=not identifier)
        position = route.get('position')
        if position is not None:
            position.clear()
            position.update(source_id=identifier, context={})

    async def fallback_delivery(self, parts, response_id, route, exclude, failed_source):
        attempted = {failed_source} if failed_source else set()
        for identifier in self.fallback_candidates(attempted):
            source = self.sources.get(identifier)
            if not source or not self.is_fallback(identifier):
                continue
            if identifier in set(exclude):
                continue
            availability = self.status(source)
            if not availability['available']:
                self.runtime.store.log('info', 'conversation', 'source.fallback.skipped', run_id=route.get('run_id', ''),
                    data={'source_id': identifier, 'reason': availability['reason']})
                continue
            self.switch_fallback_source(identifier, route)
            self.runtime.store.log('warning', 'conversation', 'source.fallback.switched', run_id=route.get('run_id', ''),
                data={'previous': failed_source, 'current': identifier})
            settings = self.runtime.config.settings.conversation
            scope = self.delivery_scope(route) if settings.ignore_similar_messages and not self.is_sink(identifier) else None
            signature = self.text_signature(parts) if scope else None
            if scope and self.ignore_similar_delivery(scope, signature, settings):
                return ('filtered', '降级目标命中相似消息过滤')
            if self.is_sink(identifier):
                return ('web_only', '外部投递失败，已降级至网页')
            results = self._publish_parts(parts, response_id, route, exclude, wait=True)
            statuses = await self._settle(results)
            if scope and statuses and all(status == 'sent' for status in statuses) and scope == self.delivery_scope(route):
                self.remember_delivery(scope, signature)
            if not self.can_fallback(statuses):
                return
            attempted.add(identifier)
            if any(status != 'unavailable' for status in statuses):
                self._invalid_sources.add(identifier)
            self.runtime.store.log('warning', 'conversation', 'source.fallback.failed', run_id=route.get('run_id', ''),
                data={'source_id': identifier, 'statuses': statuses})
            failed_source = identifier
        self.switch_fallback_source('', route)
        self.runtime.store.log('warning', 'conversation', 'source.fallback.exhausted', run_id=route.get('run_id', ''),
            data={'previous': failed_source})

    async def deliver(self, parts, response_id, route, *, exclude=()):
        """One delivery path for replies, explicit sends and framework notices."""
        if not route['send_to_source']:
            return
        if self.is_sink(route['delivery_target'] or self.delivery_target(route)):
            return ('web_only', '仅同步到网页')
        settings = self.runtime.config.settings.conversation
        if settings.ignore_parenthesized_messages and any(
                self.ignored_text(part) for part in parts):
            return ('filtered', '命中括号消息过滤')
        scope = self.delivery_scope(route) if settings.ignore_similar_messages else None
        signature = self.text_signature(parts) if scope else None
        if scope and self.ignore_similar_delivery(scope, signature, settings):
            return ('filtered', '命中相似消息过滤')
        if route['delivery_target']:
            ids = []
            for index, part in enumerate(parts):
                uid = 'response:' + response_id + ':' + str(index)
                self.runtime.deliveries.enqueue_part(route['delivery_target'], part, uid)
                ids.append(uid)
            if scope:
                self.remember_delivery(scope, signature, ids)
            return "queued"
        first = self.first_delivery_pending(route, response_id)
        failed_source = self.delivery_target(route)
        results = self._publish_parts(parts, response_id, route, exclude, wait=first or bool(scope) or route.get("receipt", False))
        if not results:
            return ('unavailable', '没有可投递的会话源')
        if first:
            self.mark_first_delivery(route, response_id)
        statuses = await self._settle(results)
        if scope and all(status == 'sent' for status in statuses) and scope == self.delivery_scope(route):
            self.remember_delivery(scope, signature)
        if not first or not self.can_fallback(statuses):
            return
        if failed_source and failed_source in self.sources:
            self._invalid_sources.add(failed_source)
        if failed_source == 'messaging.endpoint' and self.endpoint.orphaned(route['run_id']):
            return
        if self.fallback_disabled(route):
            return
        return await self.fallback_delivery(parts, response_id, route, exclude, failed_source)

    def persona_meta(self, invocation):
        if invocation is None:
            return {}
        profile = invocation.metadata.get('agent_profile') or {}
        helper = getattr(self.runtime, 'persona_chat_fields', None)
        if callable(helper):
            fields = helper(profile)
        else:
            fields = {'persona_id': profile.get('effective_persona_id') or getattr(invocation, 'persona_id', ''),
                      'persona_name': profile.get('persona_name') or ''}
            if profile.get('persona_mode') == 'managed' and profile.get('name'):
                fields['persona_name'] = profile['name']
        return {key: fields[key] for key in ('persona_id', 'persona_name')
                if isinstance(fields.get(key), str) and fields[key]}

    async def notify(self, text, *, source, response_id=None, invocation=None, run_id='',
                     send_to_source=None, delivery_target='', include_context=False, meta=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 200000:
            raise ValueError('通知文字不能为空或超过200000字符')
        response_id = response_id or uuid.uuid4().hex
        existing = self.runtime.store.one('SELECT * FROM events WHERE uid=?', (response_id,))
        if existing:
            return existing
        route = self.output_route(invocation, run_id=run_id, delivery_target=delivery_target, send_to_source=send_to_source)
        row = self.runtime.store.event('notify', source, text, target='main', uid=response_id,
            meta={**(meta or {}), 'role': 'assistant', 'exclude_context': not include_context,
                  'run_id': route['run_id'], 'response_id': response_id,
                  'delivery_target': route['delivery_target'], 'send_result_to_source': route['send_to_source'],
                  **self.persona_meta(invocation)})
        await self.deliver([{'type': 'text', 'text': text}], response_id, route)
        return row

    async def respond(self, parts, *, run_id='', response_id=None, exclude=(), delivery_target='', send_to_source=None, invocation=None, receipt=False):
        if isinstance(parts, str):
            parts = [{'type': 'text', 'text': parts}]
        if not isinstance(parts, list) or not parts or len(parts) > 30:
            raise ValueError('响应内容无效')
        for part in parts:
            if not isinstance(part, dict) or part.get('type') not in PARTS:
                raise ValueError('响应类型无效')
            field = 'text' if part['type'] == 'text' else 'url'
            if not isinstance(part.get(field), str) or not part[field].strip():
                raise ValueError('响应内容缺少 ' + field)
        parts = [{key: value for key, value in part.items() if key in ('type', 'text', 'url', 'name', 'mime')} for part in parts]
        if len(encode(parts)) > 200000:
            raise ValueError('响应过大')
        response_id = response_id or uuid.uuid4().hex
        uid = 'response:' + response_id
        if self.runtime.store.one('SELECT id FROM events WHERE uid=?', (uid,)):
            return response_id
        route = self.output_route(invocation, run_id=run_id, delivery_target=delivery_target, send_to_source=send_to_source)
        text = '\n'.join(part.get('text', '') for part in parts if part['type'] == 'text')
        self.runtime.store.event('context', 'agent', text, target='main', uid=uid,
            meta={'role': 'assistant', 'run_id': route['run_id'], 'response_id': response_id, 'parts': parts,
                  'delivery_target': route['delivery_target'], 'send_result_to_source': route['send_to_source'],
                  **self.persona_meta(invocation)})
        if receipt:
            route['receipt'] = True
        outcome = await self.deliver(parts, response_id, route, exclude=exclude)
        return outcome if receipt else response_id

    def process(self, kind, *, publish_live=True, **data):
        if publish_live:
            self.runtime.live.publish(kind, **data)
        if data.get('agent_id') != 'main':
            return
        current = self.runtime.current_run
        if current and current['id'] == data.get('run_id') and not current.get('send_result_to_source', True):
            return
        if current and current['id'] == data.get('run_id') and current.get('reply_target'):
            return
        category = 'stream' if kind.startswith('model.') else 'tool' if kind.startswith(('tool.', 'compression.')) else 'lifecycle'
        self.publish(category, response_id=data.get('request_id') or data.get('run_id', ''),
            event=kind, **data)

    async def stop(self):
        self.endpoint.shutdown()
        jobs = list(self.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        for source in list(self.sources.values()):
            self._abandon_queue(source, 'failed')
        for future in list(self._pending_results.values()):
            if not future.done():
                future.set_result('failed')
        self._pending_results.clear()
        self.sources.clear()
