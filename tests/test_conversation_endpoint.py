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
