"""Durable event intake, execution association and one-shot HTTP replies."""
import asyncio
import hashlib
import json
import time
import uuid

from fastapi import HTTPException
from .serialization import encode
from sakubot.automation.events import TriggerQueueFull, TRIGGER_MAX_BYTES


class Requests:
    def __init__(self, service):
        self.service = service
        self.runtime = service.runtime
        self.store = self.runtime.store
        self.waiters = {}
        self.clients = {}
        self.retries = {}
        self.lock = asyncio.Lock()
        self.store.db.executescript('''
        CREATE TABLE IF NOT EXISTS api_requests(
          id TEXT PRIMARY KEY,endpoint TEXT NOT NULL,source TEXT NOT NULL,payload TEXT NOT NULL,
          spec TEXT NOT NULL,created REAL NOT NULL,deadline REAL NOT NULL,status TEXT NOT NULL,
          delivered INTEGER NOT NULL DEFAULT 0,response TEXT,idem TEXT,fingerprint TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS api_request_idem ON api_requests(endpoint,idem) WHERE idem IS NOT NULL;
        CREATE INDEX IF NOT EXISTS api_request_outbox ON api_requests(delivered,created);
        ''')
        self.interrupt(None, 'HTTP 连接因框架重启而中断')

    def read(self, identifier):
        return self.store.one('SELECT * FROM api_requests WHERE id=?', (identifier,))

    def accept(self, endpoint, payload, idempotency_key=''):
        now = time.time()
        if len(idempotency_key) > 256:
            raise HTTPException(400, '幂等键过长')
        idem = hashlib.sha256(idempotency_key.encode()).hexdigest() if idempotency_key else None
        fingerprint = hashlib.sha256(json.dumps({k:payload[k] for k in ('method', 'content_type', 'query', 'body')},
            sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()).hexdigest()
        if idem:
            previous = self.store.one('SELECT * FROM api_requests WHERE endpoint=? AND idem=?', (endpoint['id'], idem))
            if previous and previous['created'] > now - 86400:
                if previous['fingerprint'] != fingerprint:
                    raise HTTPException(409, '幂等键已用于其他请求内容')
                return previous
            if previous:
                self.store.execute('UPDATE api_requests SET idem=NULL WHERE id=?', (previous['id'],))
        if self.store.one('SELECT count(*) n FROM api_requests WHERE delivered=0')['n'] >= 1000:
            raise HTTPException(503, '事件接收队列已满')
        identifier = uuid.uuid4().hex
        payload.update(request_id=identifier, endpoint_id=endpoint['id'], identity_verified=False)
        spec = {k:endpoint[k] for k in ('response_mode', 'response', 'response_status', 'timeout')}
        payload.update(response_mode=spec['response_mode'], response_deadline=now + spec['timeout'] if spec['response_mode'] == 'wait' else 0)
        if len(encode(payload).encode()) > TRIGGER_MAX_BYTES:
            raise HTTPException(413, '解析后的请求超过框架事件预算')
        response = None
        if spec['response_mode'] == 'immediate':
            body = spec['response']
            if body == {'status': 'accepted'}:
                body = {'request_id': identifier, 'status': 'accepted'}
            response = encode({'body': body, 'status_code': spec['response_status']})
        self.store.execute('INSERT INTO api_requests VALUES (?,?,?,?,?,?,?,?,0,?,?,?)',
            (identifier, endpoint['id'], endpoint['source'], encode(payload), encode(spec), now,
             now + spec['timeout'] if spec['response_mode'] == 'wait' else 0, 'accepted', response, idem, fingerprint))
        count_key = 'api:count:' + endpoint['id']
        self.store.kv_set(count_key, self.store.kv_get(count_key, 0) + 1)
        self.runtime.live.publish('api.request', endpoint_id=endpoint['id'], request_id=identifier)
        return self.read(identifier)

    def unique_event(self, event):
        if not isinstance(event, dict):
            return False
        row = self.read(event.get('id', ''))
        return bool(row and row['source'] == event.get('source') and row['deadline'])

    async def deliver(self, identifier):
        async with self.lock:
            row = self.read(identifier)
            if not row or row['delivered']:
                return
            if self.runtime.scripts.stopping:
                return
            owner, key = row['source'].split('.', 1)
            if not self.runtime.registry.loaded(owner):
                return
            try:
                executions = await self.runtime.scripts.sources.emit(owner, key, json.loads(row['payload']),
                    uid=row['id'], retry_on_full=True)
            except TriggerQueueFull:
                if row['deadline'] and row['response'] is None:
                    self.finish(row['id'], {'detail': '处理队列已满', 'request_id': row['id']}, 503, 'rejected')
                return
            except Exception as exc:
                attempts = self.retries.get(identifier, (0, 0))[0] + 1
                self.retries[identifier] = (attempts, time.time() + min(300, 2 ** min(attempts, 8)))
                self.store.log('warning', 'apis', 'api.delivery.failed',
                               data={'request_id': identifier, 'error': type(exc).__name__, 'attempts': attempts})
                return
            self.retries.pop(identifier, None)
            successful = [e for e in executions if e.get('id') and e.get('status') not in ('skipped', 'disabled', 'failed')]
            self.store.execute("UPDATE api_requests SET delivered=1,status=CASE WHEN response IS NULL OR deadline=0 THEN ? ELSE status END WHERE id=?",
                               ('delivered' if successful else 'unmatched', identifier))
            if row['deadline'] and not successful and row['response'] is None:
                self.finish(identifier, {'detail': '没有可用处理方', 'request_id': identifier}, 503, 'unmatched')

    def finish(self, identifier, body, code, status):
        response = {'body': body, 'status_code': code}
        cursor = self.store.execute('UPDATE api_requests SET response=?,status=? WHERE id=? AND response IS NULL',
                                    (encode(response), status, identifier))
        if cursor.rowcount:
            future = self.waiters.get(identifier)
            if future and not future.done():
                future.set_result(response)
            self.runtime.live.publish('api.request', request_id=identifier)
        return bool(cursor.rowcount)

    def interrupt(self, endpoint, message):
        query = 'SELECT id FROM api_requests WHERE deadline>0 AND response IS NULL'
        for row in self.store.rows(query + (' AND endpoint=?' if endpoint else ''), (endpoint,) if endpoint else ()):
            self.finish(row['id'], {'detail': message, 'request_id': row['id']}, 503, 'interrupted')

    def cancel_endpoint(self, endpoint, message):
        self.interrupt(endpoint, message)
        self.store.execute("UPDATE api_requests SET delivered=1,status='interrupted' WHERE endpoint=? AND delivered=0", (endpoint,))

    def associated(self, invocation, row):
        def matches(event):
            return isinstance(event, dict) and event.get('id') == row['id'] and event.get('source') == row['source']
        if invocation.origin == 'script':
            execution = self.store.one('SELECT input FROM automation_runs WHERE id=?', (invocation.run_id,))
            return bool(execution and matches(json.loads(execution['input']).get('event')))
        for event in invocation.metadata.get('wake_events', []):
            from sakubot.source_trust import metadata
            data = metadata(event)
            if matches(data.get('trigger_event')):
                return True
        return False

    def respond(self, invocation, identifier, body, status_code=200):
        if type(status_code) is not int or not 200 <= status_code <= 599:
            raise ValueError('响应状态码须为 200～599')
        encode(body)
        row = self.read(identifier)
        if not row or not self.associated(invocation, row):
            raise ValueError('只能回复当前执行关联的 API 请求')
        if not row['deadline']:
            raise ValueError('此请求采用立即响应策略')
        if row['response'] is not None:
            raise ValueError({'timed_out': '请求已超时', 'interrupted': '请求连接已中断',
                              'unmatched': '请求没有可用处理方', 'rejected': '请求已被拒绝'}.get(row['status'], '请求已被响应'))
        if row['deadline'] <= time.time():
            self.timeout(identifier)
            raise ValueError('请求已超时')
        if not self.finish(identifier, body, status_code, 'responded'):
            raise ValueError('请求已被其他处理方响应')
        return {'request_id': identifier, 'responded': True}

    def timeout(self, identifier):
        self.finish(identifier, {'detail': '等待业务响应超时', 'request_id': identifier}, 504, 'timed_out')

    async def wait(self, identifier, request):
        row = self.read(identifier)
        if row['response'] is not None:
            return json.loads(row['response'])
        future = self.waiters.get(identifier)
        if future is None:
            future = self.waiters[identifier] = asyncio.get_running_loop().create_future()
        self.clients[identifier] = self.clients.get(identifier, 0) + 1
        try:
            while not future.done():
                remaining = row['deadline'] - time.time()
                if remaining <= 0:
                    self.timeout(identifier)
                    break
                try:
                    await asyncio.wait_for(asyncio.shield(future), min(0.25, remaining))
                except TimeoutError:
                    if await request.is_disconnected():
                        raise HTTPException(499, '客户端连接已关闭')
            return future.result()
        finally:
            self.clients[identifier] -= 1
            if self.clients[identifier] == 0:
                self.clients.pop(identifier, None)
                self.waiters.pop(identifier, None)
                if not future.done():
                    self.finish(identifier, {'detail': '客户端连接已关闭', 'request_id': identifier}, 499, 'interrupted')

    def history(self, endpoint):
        return [{**r, 'payload': json.loads(r['payload']), 'response': json.loads(r['response']) if r['response'] else None}
                for r in self.store.rows('SELECT id,source,payload,created,deadline,status,delivered,response FROM api_requests WHERE endpoint=? ORDER BY created DESC LIMIT 20', (endpoint,))]

    async def loop(self):
        while True:
            try:
                for row in self.store.rows('SELECT id FROM api_requests WHERE delivered=0 ORDER BY created LIMIT 1000'):
                    if self.retries.get(row['id'], (0, 0))[1] <= time.time():
                        await self.deliver(row['id'])
                for row in self.store.rows('SELECT id FROM api_requests WHERE deadline>0 AND deadline<=? AND response IS NULL', (time.time(),)):
                    self.timeout(row['id'])
                self.store.execute('DELETE FROM api_requests WHERE delivered=1 AND created<?', (time.time() - 7 * 86400,))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.store.log('warning', 'apis', 'api.delivery.failed', data={'error': type(exc).__name__})
            await asyncio.sleep(1)
