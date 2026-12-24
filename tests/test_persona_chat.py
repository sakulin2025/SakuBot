import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    async def test_persona_avatar_is_validated_saved_preserved_and_removed(self):
        personas = self.runtime.personas
        saved = personas.save('头像人格', '提示词', avatar=PNG_AVATAR)
        self.assertEqual(personas.get(saved['id'])['avatar'], PNG_AVATAR)
        listed = {row['id']: row for row in personas.list()}
        self.assertEqual(listed[saved['id']]['avatar'], PNG_AVATAR)
        self.assertEqual(listed['default']['avatar'], '')

        renamed = personas.save('改名人格', '提示词', saved['id'])
        self.assertEqual(renamed['avatar'], PNG_AVATAR)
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
        self.assertEqual(message['persona_avatar'], PNG_AVATAR)

        replacement = self.runtime.personas.save('新名字', '提示词', persona['id'],
            avatar='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2ZxQAAAAASUVORK5CYII=')
        message = next(row for row in self.runtime.chat.snapshot()['messages'] if row['uid'] == 'response:history')
        self.assertEqual(message['persona_name'], '头像人格')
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
        self.assertEqual(message_packet['message']['persona_avatar'], PNG_AVATAR)

        row = self.store.one('SELECT * FROM events WHERE uid=?', ('response:live',))
        metadata = json.loads(row['meta'])
        self.assertEqual(metadata['persona_id'], persona['id'])
        self.assertEqual(metadata['persona_name'], '实时人格')
        self.assertNotIn('persona_avatar', metadata)

    async def test_runtime_persona_chat_fields(self):
        persona = self.runtime.personas.save('内存人格', '提示词', avatar=PNG_AVATAR)
        self.assertEqual(self.runtime.persona_chat_fields({
            'effective_persona_id': persona['id'], 'persona_name': '内存人格', 'name': '主 Agent',
        }), {'persona_id': persona['id'], 'persona_name': '内存人格', 'persona_avatar': PNG_AVATAR})
        self.assertEqual(self.runtime.persona_chat_fields({
            'effective_persona_id': 'managed:helper', 'persona_name': '自管理',
            'persona_mode': 'managed', 'name': '回应判断助手',
        }), {'persona_id': 'managed:helper', 'persona_name': '回应判断助手', 'persona_avatar': ''})
