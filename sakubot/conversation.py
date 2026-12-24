"""Plugin-owned main conversation sources with per-wake reply routing."""
import asyncio
from difflib import SequenceMatcher
import inspect
import re
import time
import uuid

from .store import encode


PARTS = {'text', 'image', 'video', 'file', 'audio'}
EVENTS = PARTS | {'stream', 'tool', 'lifecycle'}


class Conversation:
    def __init__(self, runtime):
        self.runtime = runtime
        self.sources = {}
        self.jobs = set()

    def declare(self, owner, identifier, name, handlers, availability=None, timeout=30):
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,40}', identifier):
            raise ValueError('对话源 ID 无效')
        key = owner + '.' + identifier
        if key in self.sources or set(handlers) - EVENTS or not all(callable(fn) for fn in handlers.values()):
            raise ValueError('对话源重复或接口无效')
        self.sources[key] = {'id': key, 'plugin_id': owner, 'name': str(name)[:100],
            'handlers': dict(handlers), 'availability': availability, 'timeout': timeout, 'queue': asyncio.Queue(maxsize=256), 'worker': None}
        self.runtime.registry.revision = uuid.uuid4().hex
        return key

    def remove(self, owner, identifier):
        key = owner + '.' + identifier
        source = self.sources.pop(key, None)
        if source and source['worker']:
            source['worker'].cancel()
        if source:
            self.runtime.registry.revision = uuid.uuid4().hex

    def remove_owner(self, owner):
        for source in list(self.sources.values()):
            if source['plugin_id'] == owner:
                self.remove(owner, source['id'].split('.', 1)[1])

    def status(self, source):
        try:
            value = source['availability']() if source['availability'] else {'available': True}
            return {'available': bool(value.get('available', True)), 'reason': str(value.get('reason', ''))[:300]}
        except Exception:
            return {'available': False, 'reason': '状态获取失败'}

    def catalog(self):
        current = self.runtime.store.kv_get('conversation.current', '')
        return {'current': current, 'items': [{'id': source['id'], 'plugin_id': source['plugin_id'],
            'name': source['name'], 'trusted': self.is_trusted(source['id']),
            'tool_events': self.syncs_tool_events(source['id']),
            'capabilities': list(source['handlers']), **self.status(source)}
            for source in self.sources.values()]}

    def is_trusted(self, identifier):
        return isinstance(identifier, str) and identifier in self.sources and self.runtime.config.settings.conversation_source_trust.get(identifier) is True

    def syncs_tool_events(self, identifier):
        return isinstance(identifier, str) and identifier in self.sources and self.runtime.config.settings.conversation_source_tool_events.get(identifier) is True

    def set_trust(self, identifier, trusted, *, requester='console', run_id=''):
        if not isinstance(identifier, str) or identifier not in self.sources or type(trusted) is not bool:
            raise ValueError('对话源或信任状态无效')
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
        settings = self.runtime.config.settings
        values = {**settings.conversation_source_tool_events, identifier: enabled}
        self.runtime.control.configuration.save_managed(conversation_source_tool_events=values)
        self.runtime.store.log('info', 'conversation', 'source.tool_events.changed', run_id=run_id,
            data={'source_id': identifier, 'tool_events': enabled, 'requester': requester})
        self.runtime.live.publish('conversation.tool_events', source_id=identifier, tool_events=enabled)

    def current_source(self):
        return self.runtime.store.kv_get('conversation.current', '')

    LAST_WAKE_SOURCE_KEY = 'conversation.last_wake_source'

    def last_wake_source(self):
        stored = self.runtime.store.kv_get(self.LAST_WAKE_SOURCE_KEY, None)
        if isinstance(stored, str):
            return stored
        inferred = self.infer_last_wake_source()
        return inferred if inferred else self.current_source()

    def infer_last_wake_source(self):
        row = self.runtime.store.one("""
            SELECT json_extract(e.meta, '$.conversation_source') AS source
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
            ORDER BY coalesce(r.started, e.at) DESC, e.id DESC LIMIT 1
        """)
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

    def select(self, identifier, *, restoring=False):
        if not restoring and identifier not in self.sources:
            raise ValueError('对话源未声明')
        current=self.runtime.current_run
        position=current.get('_reply_location') if current else None
        if position is not None:
            position.clear()
            position.update(source_id=identifier,context={})
        self.runtime.store.kv_set('conversation.current', identifier)
        self.runtime.live.publish('conversation.source', current=identifier)

    def targets(self):
        current = self.current_source()
        return [current] if current else []

    async def receive(self, owner, identifier, content, *, actor='', label='', uid=None, meta=None, wake_details=None, message_tail=None):
        key = owner + '.' + identifier
        if key not in self.sources:
            raise ValueError('对话源已卸载')
        if not isinstance(content, str) or not content.strip() or len(content) > 200000:
            raise ValueError('消息正文无效')
        # Replayed inbound packets must not move the current source again.
        uid = 'main-source:' + key + ':' + (uid or uuid.uuid4().hex)
        old = self.runtime.store.one('SELECT id,uid,kind,status FROM events WHERE uid=?', (uid,))
        if old:
            return old
        return await self.runtime.emit('wake', owner, content, target='main', actor=actor, label=label,
            uid=uid, priority=100, meta={**(meta or {}), 'conversation_source': key, 'source_trusted_at_receive': self.is_trusted(key), 'role': 'user'},
            wake_details=wake_details, message_tail=message_tail, insertion=self.runtime.config.settings.conversation.wake_insertion)

    def publish(self, kind, *, response_id, run_id='', exclude=(), **data):
        packet = {'type': kind, 'response_id': response_id, 'run_id': run_id, **data}
        current=self.runtime.current_run
        if '_reply_location' not in packet and current and current['id']==run_id and current.get('_reply_location') is not None:
            packet['_reply_location']=current['_reply_location']
        exclusions = set(exclude) | set(packet.pop('_exclude', []))
        position = packet.get('_reply_location')
        targets = [position['source_id']] if position is not None else self.targets()
        for key in targets:
            source = self.sources.get(key)
            if not key or key in exclusions:
                continue
            if not source:
                self.record({'id': key, 'plugin_id': key.split('.')[0]}, packet, 'unavailable')
                continue
            if kind == 'tool' and not self.syncs_tool_events(key):
                continue
            if kind not in source['handlers']:
                self.record(source, packet, 'unsupported')
                continue
            if not self.status(source)['available']:
                self.record(source, packet, 'unavailable')
                continue
            if source['queue'].full() and kind in PARTS:
                # Keep final content ahead of transient process updates under backpressure.
                retained = []
                while not source['queue'].empty():
                    queued = source['queue'].get_nowait()
                    source['queue'].task_done()
                    if queued['type'] in PARTS:
                        retained.append(queued)
                for queued in retained:
                    source['queue'].put_nowait(queued)
            if source['queue'].full():
                self.record(source, packet, 'failed', '对话源积压已满')
                continue
            source['queue'].put_nowait({**packet, '_exclude': list(exclusions)})
            if source['worker'] is None or source['worker'].done():
                job = asyncio.create_task(self.worker(source))
                source['worker'] = job
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)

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
            if self.sources.get(source['id']) is not source:
                source['queue'].task_done()
                return
            position = packet.get('_reply_location')
            if position is not None and position['source_id'] != source['id']:
                # Only a change within the originating wake can move its queued
                # replies. A later wake gets its own reply position.
                if packet['type'] in PARTS:
                    self.publish(packet['type'], **{key: value for key, value in packet.items() if key != 'type'})
                self.record(source, packet, 'superseded')
                source['queue'].task_done()
                continue
            handler = source['handlers'].get(packet['type'])
            if handler is None:
                self.record(source, packet, 'unsupported')
                source['queue'].task_done()
                continue
            if not self.status(source)['available']:
                self.record(source, packet, 'unavailable')
                source['queue'].task_done()
                continue
            from .reply_location import resolve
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
            except BaseException as exc:
                if durable:
                    self.runtime.store.execute("UPDATE deliveries SET status='uncertain',error=? WHERE id=?", (type(exc).__name__, delivery_id))
                else:
                    self.record(source, packet, 'failed', type(exc).__name__)
                if isinstance(exc, asyncio.CancelledError):
                    raise
            finally:
                source['queue'].task_done()

    @staticmethod
    def output_route(invocation=None, *, run_id='', delivery_target='', send_to_source=None):
        if invocation is not None:
            return {'run_id': invocation.run_id, 'delivery_target': invocation.metadata.get('reply_target', ''),
                    'send_to_source': invocation.send_result_to_source if send_to_source is None else send_to_source,
                    'position': invocation.metadata.get('_reply_location')}
        return {'run_id': run_id, 'delivery_target': delivery_target,
                'send_to_source': True if send_to_source is None else send_to_source, 'position': None}

    @staticmethod
    def ignored_text(part):
        if part.get('type') != 'text':
            return False
        text = part.get('text', '').strip()
        closing = {'(': ')', '（': '）'}.get(text[:1])
        return len(text) >= 2 and text[-1:] == closing and not any(char in text[1:-1] for char in '()（）')

    TEXT_DELIVERY_KEY = 'conversation.last_text_delivery'

    @staticmethod
    def text_similarity(left, right):
        if left == right:
            return 100.0
        if not left or not right:
            return 0.0
        return SequenceMatcher(None, left, right, autojunk=False).ratio() * 100

    @staticmethod
    def delivery_text(parts):
        if not parts or any(part.get('type') != 'text' for part in parts):
            return None
        return '\n'.join(str(part.get('text', '')).strip() for part in parts).strip()

    def ignore_similar_delivery(self, parts, settings):
        text = self.delivery_text(parts)
        if text is None:
            self.runtime.store.kv_set(self.TEXT_DELIVERY_KEY, None)
            return False
        now = time.time()
        previous = self.runtime.store.kv_get(self.TEXT_DELIVERY_KEY, None)
        if (isinstance(previous, dict) and isinstance(previous.get('text'), str)
                and isinstance(previous.get('at'), (int, float))
                and 0 <= now - previous['at'] <= settings.similar_message_window_seconds
                and self.text_similarity(previous['text'], text) >= settings.similar_message_threshold):
            return True
        self.runtime.store.kv_set(self.TEXT_DELIVERY_KEY, {'text': text, 'at': now})
        return False

    def deliver(self, parts, response_id, route, *, exclude=()):
        """One delivery path for replies, explicit sends and framework notices."""
        if not route['send_to_source']:
            return
        settings = self.runtime.config.settings.conversation
        if settings.ignore_parenthesized_messages and any(
                self.ignored_text(part) for part in parts):
            return
        if settings.ignore_similar_messages and self.ignore_similar_delivery(parts, settings):
            return
        for index, part in enumerate(parts):
            if route['delivery_target']:
                self.runtime.deliveries.enqueue_part(route['delivery_target'], part, 'response:' + response_id + ':' + str(index))
            else:
                location = {'_reply_location': route['position']} if route['position'] is not None else {}
                self.publish(part['type'], response_id=response_id, run_id=route['run_id'], exclude=exclude,
                             part_index=index, final=True, **location,
                             **{key: value for key, value in part.items() if key != 'type'})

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
        self.deliver([{'type': 'text', 'text': text}], response_id, route)
        return row

    async def respond(self, parts, *, run_id='', response_id=None, exclude=(), delivery_target='', send_to_source=None, invocation=None):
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
        self.deliver(parts, response_id, route, exclude=exclude)
        return response_id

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
        jobs = list(self.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.sources.clear()
