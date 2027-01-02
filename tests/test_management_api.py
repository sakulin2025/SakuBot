"""Offline v1 contract tests. No runtime lifespan, external services or real data."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sakubot.management.inputs import BODIES
from sakubot.management.outputs import RESPONSES


class ManagementAPI(IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        root = cls.enterClassContext(TemporaryDirectory())
        spec = importlib.util.spec_from_file_location('sakubot._test_web',
            Path(__file__).resolve().parents[1] / 'sakubot/web.py')
        web = cls.web = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, SAKUBOT_DATA=root):
            spec.loader.exec_module(web)
        cls.addClassCleanup(web.store.db.close)
        web.runtime.registry.runtime = web.runtime
        web.runtime.model = SimpleNamespace(settings=web.config.settings)

    async def asyncSetUp(self):
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.web.app), base_url='http://test'))
        self.auth = {'Authorization': 'Bearer ' + self.web.config.token}

    async def test_schema(self):
        schema = (await self.http.get('/api/v1/openapi.json')).json()
        operations = {method.upper() + ' ' + path.removeprefix('/api/v1/'): op
                      for path, methods in schema['paths'].items() for method, op in methods.items()}
        self.assertEqual(len(operations), len({op['operationId'] for op in operations.values()}))
        self.assertTrue(set(RESPONSES) <= operations.keys())
        for key in BODIES:
            self.assertIn('application/json', operations[key]['requestBody']['content'], key)
        self.assertEqual(set(schema['x-websockets']), {'/api/v1/chat/live', '/api/v1/state/live',
                                                       '/api/v1/conversation/ws'})
        self.assertNotIn('GET update-health', operations)
        self.assertIn('text/event-stream', operations['POST conversation/ask']['responses']['200']['content'])
        self.assertEqual(operations['GET artifacts/{token}']['security'], [])
        self.assertEqual(schema['security'], [{'AdminToken': []}])
        self.assertNotIn(self.web.config.token, str(schema))
        for path in ('/api/version', '/api/v1/version'):
            self.assertEqual((await self.http.get(path)).json()['supported_api_versions'], [1])

    async def test_read_parity(self):
        for name in ('config', 'setup', 'agents', 'personas', 'plugin-registry', 'chat', 'conversation-sources',
                     'events', 'wake-log', 'runs', 'deliveries', 'logs', 'tool-calls', 'model-catalog',
                     'models/speech/status', 'speech/voices', 'skills', 'skills/settings', 'skills/runs',
                     'functions', 'tool-groups', 'system-tasks', 'system-operations', 'mcp', 'service-endpoints',
                     'system-states', 'wake-prompt', 'timezones'):
            with self.subTest(name=name):
                old = await self.http.get('/api/' + name, headers=self.auth)
                new = await self.http.get('/api/v1/' + name, headers=self.auth)
                self.assertEqual(new.status_code, 200)
                self.assertEqual(new.json(), old.json())
                self.assertEqual(new.headers['X-API-Version'], '1')
                self.assertEqual(new.headers['Cache-Control'], 'no-store')

    async def test_auth_and_error_redaction(self):
        for path in ('status', 'capabilities/routes', 'conversation/uploads/key', 'extensions/example/data'):
            result = await self.http.get('/api/v1/' + path)
            self.assertEqual(result.status_code, 401)
            self.assertEqual(result.json()['code'], 'UNAUTHORIZED')
            self.assertEqual(result.json()['request_id'], result.headers['x-request-id'])
        self.assertEqual(set((await self.http.get('/api/status')).json()), {'detail'})
        for value in (b'{"token":"secret value"}', b'{"token":"secret value"', b'[]'):
            response = await self.http.patch('/api/v1/admin-token', content=value,
                headers={**self.auth, 'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn('secret value', response.text)
        self.assertEqual((await self.http.get('/api/v1/chat?limit=0', headers=self.auth)).status_code, 422)
        self.assertEqual((await self.http.get('/api/v1/runs/missing', headers=self.auth)).status_code, 404)

    async def test_validation_precedes_writes(self):
        with patch.object(self.web.runtime, 'set_main_enabled', AsyncMock()) as change:
            for body in ({'enabled': 1}, {'enabled': False, 'extra': 1}, {}, []):
                result = await self.http.patch('/api/v1/agents/main/state', headers=self.auth, json=body)
                self.assertEqual(result.status_code, 422)
            change.assert_not_awaited()
            result = await self.http.patch('/api/v1/agents/main/state', headers=self.auth, json={'enabled': False})
            self.assertEqual(result.status_code, 200)
            change.assert_awaited_once_with(False)

    async def test_v1_partial_edit_and_legacy_read(self):
        path = '/api/v1/personas'
        body = {'name': 'example', 'prompt': 'text', 'visible_plugins': [], 'failure_notice': 'keep'}
        created = (await self.http.post(path, headers=self.auth, json=body)).json()
        updated = await self.http.post(path, headers=self.auth, json={
            'id': created['id'], 'name': 'edited', 'prompt': 'new'})
        self.assertEqual(updated.json()['failure_notice'], 'keep')
        self.assertEqual(updated.json()['visible_plugins'], [])
        old = await self.http.get('/api/personas/' + created['id'], headers=self.auth)
        self.assertEqual(updated.json(), old.json())

    async def test_dynamic_dispatch_and_catalog(self):
        registry = self.web.runtime.registry
        async def echo(request):
            return {'key': request.path_params['key'], 'body': await request.json()}
        with patch.object(registry, 'plugins', [SimpleNamespace(id='example')]), patch.object(registry, 'apis', []):
            registry.add_api('example', 'echo/{key}', echo, ['POST'])
            result = await self.http.get('/api/v1/capabilities/routes', headers=self.auth)
            self.assertEqual(result.json()['items'][0]['path'], '/api/v1/extensions/example/echo/{key}')
            result = await self.http.post('/api/v1/extensions/example/echo/test', headers=self.auth, json=[1])
            self.assertEqual(result.json(), {'key': 'test', 'body': [1]})
        result = await self.http.get('/api/v1/capabilities/routes', headers=self.auth)
        self.assertEqual(result.json()['items'], [])

    async def test_tus_cross_version(self):
        endpoint = self.web.runtime.conversation.endpoint
        endpoint.configure(True)
        self.addCleanup(endpoint.configure, False)
        tus = {**self.auth, 'Tus-Resumable': '1.0.0'}
        response = await self.http.post('/api/v1/conversation/uploads', headers={**tus, 'Upload-Length': '2'})
        self.assertEqual(response.status_code, 201)
        path = response.headers['Location']
        self.assertTrue(path.startswith('/api/v1/'))
        headers = {**tus, 'Content-Type': 'application/offset+octet-stream', 'Upload-Offset': '0'}
        self.assertEqual((await self.http.patch(path, headers=headers, content=b'x')).status_code, 204)
        old = path.replace('/v1/', '/')
        self.assertEqual((await self.http.head(old, headers=tus)).headers['Upload-Offset'], '1')
        conflict = await self.http.patch(path, headers=headers, content=b'x')
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.headers['Upload-Offset'], '1')
        self.assertEqual(conflict.json()['code'], 'CONFLICT')

    async def test_socket_auth(self):
        client = TestClient(self.web.app)
        for path in ('chat/live', 'state/live'):
            with client.websocket_connect('/api/v1/' + path) as socket:
                socket.send_json({'token': 'wrong'})
                with self.assertRaises(WebSocketDisconnect) as exc:
                    socket.receive_json()
                self.assertEqual(exc.exception.code, 4401)
        with client.websocket_connect('/api/v1/state/live') as socket:
            socket.send_json({'token': self.web.config.token})
            self.assertEqual(socket.receive_json()['type'], 'snapshot')

    async def test_blank_key_preserved_and_public_config_redacted(self):
        data = {'name': 'offline', 'enabled': False, 'api_base': 'https://example.invalid/v1'}
        secret = 'fixture-secret'
        result = await self.http.post('/api/v1/providers', json={**data, 'api_key': secret}, headers=self.auth)
        self.assertEqual(result.status_code, 200)
        identifier = result.json()['id']
        result = await self.http.post('/api/v1/providers', headers=self.auth,
                                      json={**data, 'id': identifier, 'api_key': ''})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.web.config.settings.providers[0].api_key, secret)
        result = await self.http.get('/api/v1/config', headers=self.auth)
        self.assertNotIn(secret, result.text)
        self.assertTrue(result.json()['providers'][0]['api_key_configured'])
        result = await self.http.delete('/api/v1/providers/' + identifier, headers=self.auth)
        self.assertEqual(result.status_code, 200)

    async def test_status_and_chat_nonempty_projection(self):
        runtime = self.web.runtime
        with patch.object(runtime, 'current_run', {'id': 'test', 'event_id': 1, 'started': 1.25}), \
             patch.object(runtime.live, 'models', {'req': {'request_id': 'req', 'run_id': 'test',
                 'step': 1, 'content': 'partial', 'status': 'running'}}):
            for name in ('status', 'chat'):
                result = await self.http.get('/api/v1/' + name, headers=self.auth)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()['running']['id'], 'test')

    async def test_wake_cursor_and_trailer(self):
        category = {'name': 'custom', 'fields': [{'key': 'key', 'label': 'Key', 'value': 'value'}]}
        # Queue only in this isolated store. The worker is never started.
        for n in range(2):
            result = await self.http.post('/api/v1/events', headers=self.auth, json={
                'kind': 'wake', 'text': str(n), 'message_tail': [category]})
            self.assertEqual(result.status_code, 200)
        result = await self.http.get('/api/v1/wake-log?limit=1', headers=self.auth)
        cursor = result.json()['next_before']
        self.assertIsInstance(cursor, str)
        next_page = await self.http.get('/api/v1/wake-log', params={'before': cursor}, headers=self.auth)
        self.assertNotEqual(result.json()['items'][0]['id'], next_page.json()['items'][0]['id'])
