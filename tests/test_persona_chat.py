import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from sakubot.config import Config
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store, encode

PNG_AVATAR = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC'
              'AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


class PersonaChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        self.store = Store(root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(Config(), self.store)

    async def test_legacy_notices_and_persona_defaults(self):
        path = self.runtime.config.path
        path.write_text(json.dumps({'request_retry': {'max_retries': 4, 'retry_notice': '',
            'exhausted_notice': '（睡着了）', 'fatal_notice': '没精力理你了…'}, 'compression_notice': '整理'}))
        runtime = Runtime(Config(), self.store)
        self.assertEqual(runtime.config.public()['request_retry'], {'max_retries': 4})
        self.assertNotIn('compression_notice', json.loads(path.read_text()))
        old = runtime.personas.get('default')
        self.assertEqual((old['retry_notice'], old['failure_notice'], old['compression_notice']),
                         ('', '没精力理你了…', '整理'))
        new = runtime.personas.save('新', '提示')
        self.assertEqual(new['retry_notice'], '刚刚开小差了，让我尝试重新集中注意力')
        self.assertEqual(new['compression_notice'], '稍等，脑子太乱了，给我点时间让我整理一下思绪')
        runtime.personas.save('新', '提示', new['id'], failure_notice='')
        self.assertEqual(runtime.personas.save('改名', '提示', new['id'])['failure_notice'], '')
        with self.assertRaises(ValueError):
            runtime.personas.save('新', '提示', retry_notice='x' * 2001)

    async def test_model_notices_follow_invocation_persona(self):
        runtime = self.runtime
        persona = runtime.personas.save('新', '提示', retry_notice='重试', failure_notice='失败')
        runtime.conversation.notify = AsyncMock()
        runtime.prepare_agent = lambda inv: None
        runtime.prepare_wake_batch = AsyncMock()
        runtime.save_trace = lambda *args: None
        runtime.compression.compact = AsyncMock()
        for retryable in (True, False):
            async def complete(*args, **kwargs):
                error = RuntimeError('mock failure')
                if retryable:
                    for attempt in (1, 2):
                        await kwargs['on_retry'](error, attempt, 1, 'network')
                await kwargs['on_failure'](error, retryable, 2, 'mock')
                raise error
            runtime.model = Mock(complete=complete)
            inv = Invocation('notice', 'main', agent_id='main', persona_id=persona['id'],
                             metadata={'_prompt_header': 'Test', '_model_settings': runtime.config.settings})
            with self.assertRaisesRegex(RuntimeError, 'mock failure'):
                await runtime.agent_loop([{'role': 'user', 'content': 'test'}], inv)
            self.assertEqual([call.args[0] for call in runtime.conversation.notify.await_args_list],
                             ['重试', '失败'] if retryable else ['失败'])
            runtime.conversation.notify.reset_mock()

    async def test_persona_avatar_is_validated_saved_preserved_and_removed(self):
        personas = self.runtime.personas
        saved = personas.save('头像人格', '提示词', avatar=PNG_AVATAR)
        self.assertTrue(saved['avatar'].startswith(f"/api/personas/{saved['id']}/avatar/"))
        self.assertEqual(personas.get(saved['id'])['avatar'], saved['avatar'])
        listed = {row['id']: row for row in personas.list()}
        self.assertEqual(listed[saved['id']]['avatar'], saved['avatar'])
        self.assertEqual(listed['default']['avatar'], '')

        renamed = personas.save('改名人格', '提示词', saved['id'])
        self.assertEqual(renamed['avatar'], saved['avatar'])
        cleared = personas.save('改名人格', '提示词', saved['id'], avatar='')
        self.assertEqual(cleared['avatar'], '')

        with self.assertRaisesRegex(ValueError, '头像格式无效'):
            personas.save('坏头像', '提示词', avatar='data:image/svg+xml;base64,PHN2Zz4=')
        with self.assertRaisesRegex(ValueError, '头像内容无效'):
            personas.save('坏头像', '提示词', avatar='data:image/png;base64,aGVsbG8=')
        with self.assertRaisesRegex(ValueError, '头像文件过大'):
            personas.save('坏头像', '提示词', avatar='data:image/png;base64,' + 'A' * 300001)

        personas.delete(saved['id'])
        with self.assertRaisesRegex(ValueError, '人格不存在'):
            personas.get(saved['id'])

    async def test_chat_history_resolves_persona_and_current_avatar_from_run_trace(self):
        persona = self.runtime.personas.save('头像人格', '提示词', avatar=PNG_AVATAR)
        user = self.store.event('wake', 'web-chat', '你好', target='main', meta={'role': 'user'})
        self.store.execute('INSERT INTO runs(id,event_id,started,status,trace) VALUES (?,?,?,?,?)',
            ('run-history', user['id'], 1, 'done', encode({
                'persona_id': persona['id'],
                'agent_profile': {'effective_persona_id': persona['id'], 'persona_name': '头像人格'},
            })))
        self.store.event('context', 'agent', '历史回答', target='main', uid='response:history',
            meta={'role': 'assistant', 'run_id': 'run-history', 'parts': [{'type': 'text', 'text': '历史回答'}]})

        snapshot = self.runtime.chat.snapshot()
        message = next(row for row in snapshot['messages'] if row['uid'] == 'response:history')
        self.assertEqual(message['role'], 'assistant')
        self.assertEqual(message['persona_id'], persona['id'])
        self.assertEqual(message['persona_name'], '头像人格')
        self.assertEqual(message['persona_avatar'], persona['avatar'])

        replacement = self.runtime.personas.save('新名字', '提示词', persona['id'],
            avatar='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2ZxQAAAAASUVORK5CYII=')
        message = next(row for row in self.runtime.chat.snapshot()['messages'] if row['uid'] == 'response:history')
        self.assertEqual(message['persona_name'], '头像人格')
        self.assertNotEqual(persona['avatar'], replacement['avatar'])
        self.assertEqual(message['persona_avatar'], replacement['avatar'])

    async def test_managed_persona_uses_agent_name_without_library_avatar(self):
        user = self.store.event('wake', 'web-chat', '你好', target='main', meta={'role': 'user'})
        self.store.execute('INSERT INTO runs(id,event_id,started,status,trace) VALUES (?,?,?,?,?)',
            ('run-managed', user['id'], 1, 'done', encode({
                'persona_id': 'managed:helper',
                'agent_profile': {'effective_persona_id': 'managed:helper', 'persona_name': '自管理',
                                  'persona_mode': 'managed', 'name': '回应判断助手'},
            })))
        self.store.event('context', 'agent', '判断结果', target='main', uid='response:managed',
            meta={'role': 'assistant', 'run_id': 'run-managed'})
        message = next(row for row in self.runtime.chat.snapshot()['messages'] if row['uid'] == 'response:managed')
        self.assertEqual(message['persona_id'], 'managed:helper')
        self.assertEqual(message['persona_name'], '回应判断助手')
        self.assertEqual(message['persona_avatar'], '')

    async def test_new_responses_store_persona_metadata_and_live_message_includes_avatar(self):
        persona = self.runtime.personas.save('实时人格', '提示词', avatar=PNG_AVATAR)
        invocation = Invocation('run-live', 'main', agent_id='main')
        invocation.persona_id = persona['id']
        invocation.metadata['agent_profile'] = {
            'effective_persona_id': persona['id'], 'persona_name': '实时人格', 'name': '主 Agent',
        }
        queue = self.runtime.live.subscribe()
        await self.runtime.conversation.respond('实时回答', invocation=invocation, response_id='live')
        packets = []
        while not queue.empty():
            packets.append(queue.get_nowait())
        message_packet = next(packet for packet in packets if packet['type'] == 'message')
        self.assertEqual(message_packet['message']['persona_name'], '实时人格')
        self.assertEqual(message_packet['message']['persona_avatar'], persona['avatar'])

        row = self.store.one('SELECT * FROM events WHERE uid=?', ('response:live',))
        metadata = json.loads(row['meta'])
        self.assertEqual(metadata['persona_id'], persona['id'])
        self.assertEqual(metadata['persona_name'], '实时人格')
        self.assertNotIn('persona_avatar', metadata)

    async def test_runtime_persona_chat_fields(self):
        persona = self.runtime.personas.save('内存人格', '提示词', avatar=PNG_AVATAR)
        self.assertEqual(self.runtime.persona_chat_fields({
            'effective_persona_id': persona['id'], 'persona_name': '内存人格', 'name': '主 Agent',
        }), {'persona_id': persona['id'], 'persona_name': '内存人格', 'persona_avatar': persona['avatar']})
        self.assertEqual(self.runtime.persona_chat_fields({
            'effective_persona_id': 'managed:helper', 'persona_name': '自管理',
            'persona_mode': 'managed', 'name': '回应判断助手',
        }), {'persona_id': 'managed:helper', 'persona_name': '回应判断助手', 'persona_avatar': ''})

    async def test_avatar_resource_requires_auth_and_matches_version(self):
        import base64
        from fastapi import FastAPI, Header
        from httpx import ASGITransport, AsyncClient
        from sakubot.auth import require_admin
        from sakubot.console_api import register_console_api

        async def authorize(authorization: str = Header(default="")):
            require_admin(authorization, 'test-token')

        app = FastAPI()
        register_console_api(app, authorize, self.runtime.config, self.store, self.runtime, None)
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            client.headers['Authorization'] = 'Bearer test-token'
            data = (await client.post('/api/personas', json={
                'name': '头像', 'prompt': '测试', 'avatar': PNG_AVATAR})).json()
            path = data['avatar']
            self.assertNotIn('base64', json.dumps(data))
            result = await client.get(path)
            self.assertEqual(result.content, base64.b64decode(PNG_AVATAR.split(',')[1]))
            self.assertEqual(result.headers['content-type'], 'image/png')
            self.assertIn('private', result.headers['cache-control'])
            self.assertEqual(result.headers['vary'], 'Authorization')
            self.assertEqual((await client.get(path, headers={'Authorization': ''})).status_code, 401)
            self.assertEqual((await client.get(path + '0')).status_code, 404)
            self.runtime.current_run = {'persona_id': data['id'], 'persona_avatar': path}
            queue = self.runtime.live.subscribe()
            self.runtime.personas.save('头像', '测试', data['id'], avatar='')
            packet = queue.get_nowait()
            self.assertEqual((packet['type'], packet['persona_id'], packet['persona_avatar']),
                             ('persona.avatar', data['id'], ''))
            self.assertEqual(self.runtime.current_run['persona_avatar'], '')
            self.assertEqual((await client.get(path)).status_code, 404)
