import asyncio
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, Header
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sakubot.auth import require_admin
from sakubot.config import Config, Settings
from sakubot.conversation_endpoint import SOURCE
from sakubot.endpoint_api import register_endpoint
from sakubot.runtime import Runtime
from sakubot.store import Store


class EndpointTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        self.enterContext(patch.object(Settings, 'ready', return_value=True))
        self.gate = asyncio.Event()

        @asynccontextmanager
        async def lifespan(app):
            runtime = self.runtime = Runtime(Config(), Store(root))
            runtime.prepare_agent = Mock(return_value={})
            runtime.prompt = Mock(return_value=[])
            runtime.collect_wake_context = AsyncMock()
            runtime.agent_loop = self.agent
            self.endpoint = runtime.conversation.endpoint
            register_endpoint(app, runtime, auth)
            self.endpoint.configure(True)
            worker = self.worker = asyncio.create_task(runtime.worker())
            try:
                yield
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                await runtime.conversation.stop()
                runtime.store.db.close()

        app = FastAPI(lifespan=lifespan)

        async def auth(authorization: str = Header(default='')):
            require_admin(authorization, self.runtime.config.token)

        self.client = self.enterContext(TestClient(app))
        self.headers = {'Authorization': 'Bearer ' + self.runtime.config.token}

    def test_upload(self):
        url = '/api/conversation/uploads'
        self.assertEqual(self.client.post(url).status_code, 401)
        self.client.portal.call(self.endpoint.configure, False)
        self.assertEqual(self.client.post(url, headers=self.headers).status_code, 404)
        self.client.portal.call(self.endpoint.configure, True)
        for args in [dict(files={'file': ('中文.txt', b'abc')}),
                     dict(params={'filename': '中文.txt'}, content=b'abc')]:
            response = self.client.post(url, headers=self.headers, **args)
            self.assertEqual(response.status_code, 201)
            path = self.runtime.workspace.path(response.json()['path'])
            self.assertEqual(path.name, '中文.txt')
            self.assertEqual(path.read_bytes(), b'abc')
        self.assertEqual(self.client.post(url + '?filename=../x', headers=self.headers).status_code, 400)

    def test_resumable_upload(self):
        url = '/api/conversation/uploads'
        headers = {**self.headers, 'Tus-Resumable': '1.0.0'}
        self.assertEqual(self.client.options(url, headers=headers).headers['Tus-Extension'], 'creation')
        response = self.client.post(url, headers={**headers, 'Upload-Length': '6',
                                                  'Upload-Metadata': 'filename YS50eHQ='})
        self.assertEqual(response.status_code, 201)
        resource = response.headers['location']
        def append(offset, body):
            return self.client.patch(resource, content=body, headers={
                **headers, 'Content-Type': 'application/offset+octet-stream', 'Upload-Offset': str(offset)})
        self.assertEqual(append(0, b'abc').status_code, 204)
        self.assertEqual(append(0, b'abc').status_code, 409)
        self.assertEqual(append(3, b'defg').status_code, 413)
        self.assertEqual(self.client.head(resource, headers=headers).headers['Upload-Offset'], '3')
        self.assertNotIn('path', self.client.get(resource, headers=headers).json())
        last = append(3, b'def')
        self.assertEqual(last.status_code, 204)
        path = last.headers['Upload-Path']
        self.assertEqual(self.client.get(resource, headers=headers).json()['path'], path)
        self.assertEqual(self.runtime.workspace.path(path).read_bytes(), b'abcdef')
        self.assertEqual(append(6, b'x').status_code, 409)
        empty = self.client.post(url, headers={**headers, 'Upload-Length': '0'})
        self.assertEqual(self.runtime.workspace.path(empty.json()['path']).read_bytes(), b'')

    async def agent(self, messages, inv):
        c = self.runtime.conversation
        text = inv.metadata['wake_events'][0]['text']
        if text == 'hold':
            await self.gate.wait()
        if text == 'fail':
            raise ValueError('private error')
        for kind in ('tool.started', 'tool.completed'):
            c.process(kind, run_id=inv.run_id, agent_id='main', name='demo', call_id='a', arguments={'secret': 1})
        await c.respond('first', invocation=inv, response_id=inv.run_id + ':first')
        return text, {}

    def connect(self):
        return self.client.websocket_connect('/api/conversation/ws', headers=self.headers)

    def ask(self, text):
        response = self.client.post('/api/conversation/ask', headers=self.headers, json={'text': text, 'request_id': 'q'})
        self.assertEqual(response.status_code, 200)
        return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]

    def test_sse_without_socket(self):
        c = self.runtime.conversation
        item = self.client.portal.call(c.catalog)['items'][0]
        self.assertEqual((item['trusted'], item['tool_events'], item['fallback'], item['connection_state']),
                         (True, True, False, 'disconnected'))
        with self.assertRaises(ValueError):
            c.declare('messaging', 'endpoint', 'fake', {})
        with self.assertRaises(ValueError):
            c.set_fallback(SOURCE, True)
        events = self.ask('hello')
        self.assertEqual([e['type'] for e in events], ['accepted', 'run.started', 'tool.started', 'tool.completed',
                                                       'message', 'message', 'run.finished'])
        self.assertEqual([e['content']['text'] for e in events if e['type'] == 'message'], ['first', 'hello'])
        self.assertTrue(all(e['request_id'] == 'q' for e in events))
        self.assertNotIn('secret', str(events))
        self.assertEqual(self.client.portal.call(c.current_source), '')
        self.assertFalse(self.endpoint.channels)

    def test_persona_fields_on_both_transports(self):
        avatar = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
        persona = self.client.portal.call(self.runtime.personas.save, '测试人格', 'private prompt', 'default', None, avatar)

        def prepare(inv):
            inv.metadata['agent_profile'] = {'effective_persona_id': 'default', 'persona_name': persona['name'],
                                             'prompt': persona['prompt']}
            return Runtime.prepare_agent(self.runtime, inv)

        self.runtime.prepare_agent.side_effect = prepare
        expected = {'persona_id': 'default', 'persona_name': '测试人格', 'persona_avatar': persona['avatar']}
        self.assertTrue(expected['persona_avatar'].startswith('/api/personas/default/avatar/'))
        sse = self.ask('hello')
        with self.connect() as socket:
            self.assertEqual(socket.receive_json()['type'], 'connected')
            socket.send_json({'text': 'world'})
            frames = []
            while not frames or frames[-1]['type'] != 'run.finished':
                frames.append(socket.receive_json())
        for events in (sse, frames):
            self.assertNotIn('private prompt', str(events))
            self.assertNotIn('base64', str(events))
            self.assertEqual([e['type'] for e in events if 'persona_id' in e],
                             ['run.started', 'message', 'message'])
            for event in events:
                if event['type'] in ('run.started', 'message'):
                    self.assertEqual({key: event[key] for key in expected}, expected)

    def test_auth_and_disabled(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/api/conversation/ws'):
                pass
        self.assertEqual(self.client.post('/api/conversation/ask', json={'text': 'x'}).status_code, 401)
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()['type'], 'connected')
            self.client.portal.call(self.endpoint.configure, False)
            self.assertEqual(ws.receive_json()['reason'], 'disabled')
        self.assertEqual(self.client.post('/api/conversation/ask', headers=self.headers, json={'text': 'x'}).status_code, 404)

    def test_wait_cancel_third_and_drain(self):
        with self.connect() as old:
            self.assertEqual(old.receive_json()['type'], 'connected')
            old.send_json({'text': 'hold'})
            self.assertEqual(old.receive_json()['type'], 'accepted')
            self.assertEqual(old.receive_json()['type'], 'run.started')
            old.send_json({'text': 'second'})
            self.assertEqual(old.receive_json()['type'], 'accepted')
            with self.connect() as waiting:
                self.assertEqual(waiting.receive_json()['type'], 'waiting')
                self.assertEqual(old.receive_json()['type'], 'draining')
                with self.connect() as third:
                    self.assertEqual(third.receive_json()['reason'], 'busy')
                old.send_json({'text': 'rejected'})
                self.assertEqual(old.receive_json()['code'], 'busy')
                waiting.send_json({'type': 'cancel_wait'})
                self.assertEqual(old.receive_json()['type'], 'resumed')
            with self.connect() as new:
                self.assertEqual(new.receive_json()['type'], 'waiting')
                self.client.portal.call(self.gate.set)
                received = []
                while True:
                    event = old.receive_json()
                    if event['type'] == 'disconnected':
                        self.assertFalse(event['reconnect'])
                        self.assertEqual(event['reason'], 'replaced')
                        break
                    received.append(event)
                self.assertEqual(sum(e['type'] == 'run.finished' for e in received), 2)
                self.assertEqual(new.receive_json()['type'], 'connected')

    def test_single_request_isolation_and_idle_replacement(self):
        with self.connect() as old:
            self.assertEqual(old.receive_json()['type'], 'connected')
            self.assertEqual(self.ask('fail')[-1]['status'], 'failed')
            self.assertEqual(self.ask('isolated')[-1]['status'], 'done')
            with self.connect() as new:
                self.assertEqual(old.receive_json()['reason'], 'replaced')
                self.assertEqual(new.receive_json()['type'], 'connected')
        self.assertEqual(self.client.portal.call(self.runtime.conversation.current_source), SOURCE)

    def test_orphaned_run_never_reaches_successor(self):
        with self.connect() as old:
            self.assertEqual(old.receive_json()['type'], 'connected')
            old.send_json({'text': 'hold'})
            self.assertEqual(old.receive_json()['type'], 'accepted')
            self.assertEqual(old.receive_json()['type'], 'run.started')
        with self.connect() as new:
            self.assertEqual(new.receive_json()['type'], 'connected')
            self.client.portal.call(self.gate.set)
            new.send_json({'text': 'new', 'request_id': 'new'})
            frames = []
            while not frames or frames[-1]['type'] != 'run.finished':
                frames.append(new.receive_json())
            self.assertTrue(all(e.get('request_id') == 'new' for e in frames))
            self.assertEqual([e['content']['text'] for e in frames if e['type'] == 'message'], ['first', 'new'])

    def test_parallel_asks_do_not_share_filter_or_socket(self):
        from concurrent.futures import ThreadPoolExecutor
        self.runtime.config.settings.conversation.ignore_similar_messages = True
        with self.connect() as ws, ThreadPoolExecutor(2) as pool:
            self.assertEqual(ws.receive_json()['type'], 'connected')
            futures = [pool.submit(self.ask, text) for text in ['one', 'two']]
            for future, expected in zip(futures, ['one', 'two']):
                frames = future.result(timeout=5)
                self.assertEqual([e['content']['text'] for e in frames if e['type'] == 'message'], ['first', expected])
            self.client.portal.call(self.endpoint.configure, False)
            self.assertEqual(ws.receive_json()['reason'], 'disabled')

    def test_attachment_requires_admin_and_separate_reference(self):
        from sakubot.artifacts import publish
        from types import SimpleNamespace
        path = self.runtime.config.root / 'sample.txt'
        path.write_text('sample')
        media = publish(SimpleNamespace(runtime=self.runtime, id='test'), path)
        item = self.endpoint.content({'type': 'file', **media})
        self.assertNotIn(media['url'].split('/')[-1], item['url'])
        self.assertEqual(self.client.get(item['url']).status_code, 401)
        self.assertEqual(self.client.get(item['url'], headers=self.headers).text, 'sample')
        self.client.portal.call(self.endpoint.configure, False)
        self.assertEqual(self.client.get(item['url'], headers=self.headers).status_code, 404)

    def test_settings_hot_reload(self):
        self.runtime.model = Mock()
        self.runtime.sync_main_worker = AsyncMock()
        self.client.portal.call(self.endpoint.configure, False)
        for enabled in (True, False):
            self.client.portal.call(self.runtime.control.configuration.patch,
                                    {'conversation': {'endpoint_enabled': enabled}})
            self.assertEqual(self.endpoint.enabled, enabled)
            self.assertEqual(self.runtime.config.settings.conversation.endpoint_enabled, enabled)

    def test_waiting_socket_disconnect_and_interruption(self):
        with self.connect() as old:
            self.assertEqual(old.receive_json()['type'], 'connected')
            old.send_json({'text': 'hold'})
            self.assertEqual(old.receive_json()['type'], 'accepted')
            self.assertEqual(old.receive_json()['type'], 'run.started')
            with self.connect() as waiting:
                self.assertEqual(waiting.receive_json()['type'], 'waiting')
                self.assertEqual(old.receive_json()['type'], 'draining')
            self.assertEqual(old.receive_json()['type'], 'resumed')
            self.client.portal.call(self.worker.cancel)
            self.assertEqual(old.receive_json()['status'], 'interrupted')

    def test_optional_source_fields_per_request(self):
        from sakubot.message_tail import prepare
        from sakubot.wake_content import event_message

        with self.connect() as ws:
            self.assertEqual(ws.receive_json()['type'], 'connected')
            for values in ({'username': ' 林 ', 'source': 'A&B'}, {'username': '林'}, {},
                           {'username': '林', 'source': '  '}):
                ws.send_json({'type': 'ask', 'text': 'test', **values})
                while ws.receive_json()['type'] != 'run.finished':
                    pass
        for values in ({'source': '<桌面>'}, {'username': None}, {'username': '林', 'source': '手机'}):
            result = self.client.post('/api/conversation/ask', headers=self.headers, json={'text': 'test', **values})
            self.assertEqual(result.status_code, 200)
        rows = self.client.portal.call(self.runtime.store.rows,
            "SELECT * FROM events WHERE kind='wake' ORDER BY id")
        messages = [event_message(row) for row in rows]
        prepare(messages)
        self.assertEqual([m['content'].partition('<source>')[2] for m in messages], [
            '\n- 用户名：林\n- 来源：A&amp;B\n</source>', '', '', '\n- 用户名：林\n</source>',
            '\n- 来源：&lt;桌面&gt;\n</source>', '', '\n- 用户名：林\n- 来源：手机\n</source>'])
        self.assertTrue(all(row['source'] == 'messaging' and not row['actor'] for row in rows))
        self.assertTrue(all(json.loads(row['meta'])['conversation_source'] == SOURCE for row in rows))

    def test_source_field_validation(self):
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()['type'], 'connected')
            ws.send_json({'text': 'hello', 'source': 'A\n- 用户名：B'})
            self.assertEqual(ws.receive_json()['code'], 'invalid_request')
        result = self.client.post('/api/conversation/ask', headers=self.headers, json={'text': 'hi', 'username': 42})
        self.assertEqual(result.status_code, 422)

    def test_custom_source_fields_follow_adjacent_messages_across_transports(self):
        from sakubot.message_tail import prepare
        from sakubot.wake_content import event_message

        with self.connect() as ws:
            self.assertEqual(ws.receive_json()['type'], 'connected')
            ws.send_json({'text': 'test', 'username': '林', 'source_fields': {'设备': '移动端', '频道': 'a&b'}})
            while ws.receive_json()['type'] != 'run.finished':
                pass
        for fields in ({'频道': 'a&b', '设备': ' 桌面 '}, {'设备': None, '频道': ' '}, {'设备': '桌面'}):
            response = self.client.post('/api/conversation/ask', headers=self.headers,
                                        json={'text': 'test', 'source_fields': fields})
            self.assertEqual(response.status_code, 200)
        rows = self.client.portal.call(self.runtime.store.rows,
            "SELECT * FROM events WHERE kind='wake' ORDER BY id")
        messages = [event_message(row) for row in rows]
        prepare(messages)
        self.assertEqual([m['content'].partition('<source>')[2] for m in messages], [
            '\n- 用户名：林\n- 设备：移动端\n- 频道：a&amp;b\n</source>',
            '\n- 设备：桌面\n</source>', '', '\n- 设备：桌面\n</source>'])
        for fields in ({'来源': 'fake'}, {'x': '1', ' x ': '2'}, {'a\nb': 'x'}, {'a': 'x\ny'}):
            response = self.client.post('/api/conversation/ask', headers=self.headers,
                                        json={'text': 'test', 'source_fields': fields})
            self.assertEqual(response.status_code, 422)
