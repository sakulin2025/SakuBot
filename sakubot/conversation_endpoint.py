"""Process-local ownership of the fixed endpoint source and its reply channels."""
import asyncio
import re
import time
import uuid

from .conversation import DeliveryRejected, PARTS
from .message_tail import section

SOURCE = 'messaging.endpoint'
PERSONA_FIELDS = ('persona_id', 'persona_name', 'persona_avatar')


class Channel:
    def __init__(self, temporary=False):
        self.id = uuid.uuid4().hex
        self.temporary = temporary
        self.out = asyncio.Queue()
        self.pending = {}
        self.seq = 0
        self.closed = False
        self.tools = {}

    def emit(self, kind, *, receipt=None, **fields):
        self.seq += 1
        self.out.put_nowait((dict(type=kind, seq=self.seq, **fields), receipt))

    def close(self, reason):
        if not self.closed:
            self.closed = True
            self.emit('disconnected', reason=reason, reconnect=False)

    def discard(self):
        self.closed = True
        while not self.out.empty():
            _, receipt = self.out.get_nowait()
            if receipt and not receipt.done():
                receipt.set_result(False)


class Endpoint:
    def __init__(self, conversation):
        self.conversation = conversation
        self.runtime = conversation.runtime
        self.active = self.waiting = None
        self.channels = {}
        self.runs = {}
        self.files = {}

    @property
    def enabled(self):
        return SOURCE in self.conversation.sources

    def configure(self, enabled):
        if enabled == self.enabled:
            return
        if enabled:
            handlers = dict.fromkeys(PARTS | {'tool', 'lifecycle'}, self.send)
            self.conversation._register_source('messaging', 'endpoint', '会话端点', handlers,
                self.status, 30, False, builtin=True, sink=False)
            return
        self.shutdown()
        if self.conversation.current_source() == SOURCE:
            self.conversation.select('', restoring=True, touch=False)
        self.conversation.remove('messaging', 'endpoint', _allow_builtin=True)

    def shutdown(self):
        for channel in self.channels.values():
            channel.close('disabled')
        self.channels.clear()
        self.files.clear()
        self.active = self.waiting = None

    def status(self):
        return {'available': bool(self.active), 'reason': '' if self.active else '未连接'}

    def connect(self, channel):
        if not self.enabled:
            channel.close('disabled')
        elif self.waiting:
            channel.close('busy')
        else:
            self.channels[channel.id] = channel
            if self.active and (self.active.pending or self.active.id in self.runs.values()):
                self.waiting = channel
                channel.emit('waiting')
                self.active.emit('draining')
            else:
                self.promote(channel)

    def promote(self, channel):
        if self.active:
            self.channels.pop(self.active.id, None)
            self.active.close('replaced')
        self.active, self.waiting = channel, None
        current = self.runtime.current_run
        if current and current.get('_temporary_wake'):
            # Keep the temporary reply cell intact. Change its return destination.
            current['_endpoint_return'] = True
        else:
            self.conversation.select(SOURCE)
            if current and current.get('kind') != 'compression':
                self.runs.setdefault(current['id'], channel.id)
        channel.emit('connected')

    def leave(self, channel):
        channel.discard()
        self.channels.pop(channel.id, None)
        if channel is self.waiting:
            self.waiting = None
            if self.active:
                self.active.emit('resumed')
        elif channel is self.active:
            self.active = None
            if self.waiting:
                self.promote(self.waiting)

    async def submit(self, channel, text, request_id, *, username=None, source=None, source_fields=None):
        if not self.enabled or channel.closed:
            raise ValueError('disabled')
        if not channel.temporary and (channel is not self.active or self.waiting):
            raise ValueError('busy')
        if request_id in channel.pending.values():
            raise ValueError('duplicate_request')
        self.channels[channel.id] = channel
        fields = []
        if username:
            fields.append(('username', '用户名', username))
        if source:
            fields.append(('source', '来源', source))
        fields.extend(('custom.' + label, label, value)
                      for label, value in (source_fields or {}).items() if value)
        event = await self.conversation.receive('messaging', 'endpoint', text, temporary=channel.temporary,
            message_tail=[section('source', fields, source=SOURCE)] if fields else None,
            label='会话端点', meta={'endpoint_channel': channel.id, 'endpoint_request': request_id})
        channel.pending[event['id']] = request_id
        channel.emit('accepted', request_id=request_id)

    def bind(self, run_id, data):
        if data.get('conversation_source') == SOURCE:
            self.runs[run_id] = data.get('endpoint_channel', '')

    def target(self, run_id):
        if run_id and run_id in self.runs:
            return self.runs[run_id]
        if not self.active:
            return ''
        current = self.runtime.current_run
        if run_id and current and current['id'] == run_id and current.get('kind') != 'compression':
            self.runs[run_id] = self.active.id
        return self.active.id

    def orphaned(self, run_id):
        return run_id in self.runs and self.runs[run_id] not in self.channels

    def freeze(self, packet):
        run_id = packet['run_id']
        key = self.target(run_id)
        # Capture the matching run before asynchronous delivery can advance to another run.
        if packet['type'] in PARTS:
            current = self.runtime.current_run
            profile = current if current and current['id'] == run_id else {}
            packet = {**packet, **{field: profile.get(field, '') for field in PERSONA_FIELDS}}
        return {**packet, 'endpoint_channel': key, '_reply_location': None,
                'endpoint_requests': self.requests(self.channels.get(key), run_id)}

    def requests(self, channel, run_id):
        current = self.runtime.current_run
        if not channel or not current or current['id'] != run_id:
            return {}
        ids = [channel.pending[i] for i in current.get('_endpoint_events', []) if i in channel.pending]
        return {'request_id': ids[0], 'request_ids': ids} if ids else {}

    async def finish(self, run_id, status, event_ids):
        channel = self.channels.get(self.runs.get(run_id))
        if channel:
            source = self.conversation.sources.get(SOURCE)
            if source:
                await source['queue'].join()
            ids = []
            for identifier in event_ids:
                if identifier in channel.pending:
                    row = self.runtime.store.one('SELECT status FROM events WHERE id=?', (identifier,))
                    if not row or row['status'] != 'pending':
                        ids.append(channel.pending.pop(identifier))
            if not channel.closed:
                refs = {'request_id': ids[0], 'request_ids': ids} if ids else {}
                channel.emit('run.finished', run_id=run_id, status=status, **refs)
        self.runs.pop(run_id, None)
        self.check_waiter()

    def check_waiter(self):
        if self.waiting and self.active and not self.active.pending and self.active.id not in self.runs.values():
            self.promote(self.waiting)

    def reap(self, channel):
        # Reset/cancellation can retire a queued wake before a run starts.
        for identifier in list(channel.pending):
            row = self.runtime.store.one('SELECT status FROM events WHERE id=?', (identifier,))
            if not row or row['status'] in ('cancelled', 'expired', 'skipped'):
                channel.emit('run.finished', request_id=channel.pending.pop(identifier), status='interrupted')
        self.check_waiter()

    def content(self, packet):
        item = {key: packet[key] for key in ('type', 'text', 'name', 'mime', 'url') if key in packet}
        match = re.fullmatch(r'/api/artifacts/([a-f0-9]{64})', item.get('url', ''))
        if match:
            now = time.time()
            self.files = {key: value for key, value in self.files.items() if value[1] > now}
            key = uuid.uuid4().hex
            self.files[key] = (match[1], now + 3600)
            item.update(url='/api/conversation/files/' + key, expires=now + 3600)
        return item

    async def send(self, packet):
        channel = self.channels.get(packet['endpoint_channel'])
        if not channel or channel.closed:
            raise DeliveryRejected('未连接')
        run_id = packet['run_id']
        fields = dict(run_id=run_id, **packet.get('endpoint_requests', {}))
        kind = packet.get('event')
        if packet['type'] in PARTS:
            kind = 'message'
            fields.update(content=self.content(packet), response_id=packet['response_id'],
                          part_index=packet.get('part_index', 0))
        elif kind in ('tool.started', 'tool.completed', 'tool.failed'):
            call = packet.get('call_id', '')
            fields.update(call_id=call, name=packet.get('name', ''))
            if kind == 'tool.started':
                channel.tools[call] = time.monotonic()
            else:
                started = channel.tools.pop(call, None)
                if started is not None:
                    fields['duration_ms'] = round((time.monotonic() - started) * 1000)
            if packet.get('display'):
                fields['display'] = packet['display']
        elif kind != 'run.started':
            return
        if kind in ('run.started', 'message'):
            fields.update({field: packet.get(field, '') for field in PERSONA_FIELDS})
        receipt = asyncio.get_running_loop().create_future()
        channel.emit(kind, receipt=receipt, **fields)
        if not await receipt:
            raise DeliveryRejected('连接已断开')
