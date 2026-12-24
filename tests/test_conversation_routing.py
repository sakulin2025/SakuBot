import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sakubot.config import Settings
from sakubot.conversation import Conversation
from sakubot.plugin import Invocation
from sakubot.store import Store
from sakubot.system.messaging import Extension as Messaging
from sakubot.system.workspace import Extension as Workspace


class ConversationRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name))
        self.addCleanup(store.db.close)
        self.settings = Settings()
        self.runtime = SimpleNamespace(store=store, registry=SimpleNamespace(),
                                       current_run=None, live=Mock(),
                                       config=SimpleNamespace(settings=self.settings))
        self.conversation = Conversation(self.runtime)
        self.runtime.conversation = self.conversation
        self.runtime.tool_access = Mock()
        self.addAsyncCleanup(self.conversation.stop)
        self.blocked = asyncio.Event()
        self.release = asyncio.Event()
        self.addCleanup(self.release.set)
        self.received = []
        self.tool_received = []

        def receiver(source, field):
            async def receive(packet):
                if field == 'received' and packet['text'] == 'hold':
                    self.blocked.set()
                    await self.release.wait()
                if field == 'received':
                    getattr(self, field).append((source, packet['text'], packet['reply_context']))
                else:
                    getattr(self, field).append((source, packet['event'], packet.get('name'), packet['reply_context']))
            return receive

        for name in ('alpha', 'bravo'):
            self.conversation.declare('chat', name, name, {
                'text': receiver('chat.' + name, 'received'),
                'tool': receiver('chat.' + name, 'tool_received'),
            })

    def activate(self, identifier, source, root):
        self.runtime.current_run = {'id': identifier}
        self.conversation.select(source)
        position = {'source_id': source, 'context': {'root_id': root}}
        self.runtime.current_run['_reply_location'] = position
        return position

    async def hold_first_delivery(self):
        position = self.activate('first', 'chat.alpha', 'root-a')
        self.conversation.publish('text', response_id='blocker', run_id='first', text='hold')
        await asyncio.wait_for(self.blocked.wait(), 1)
        self.conversation.publish('text', response_id='queued', run_id='first', text='queued')
        return position

    async def flush(self):
        self.release.set()
        for source in self.conversation.sources.values():
            await asyncio.wait_for(source['queue'].join(), 1)

    async def test_later_wake_cannot_redirect_previous_run(self):
        await self.hold_first_delivery()
        self.activate('second', 'chat.bravo', 'root-b')
        self.conversation.publish('text', response_id='second', run_id='second', text='second')
        await self.flush()
        self.assertCountEqual(self.received, [
            ('chat.alpha', 'hold', {'root_id': 'root-a'}),
            ('chat.alpha', 'queued', {'root_id': 'root-a'}),
            ('chat.bravo', 'second', {'root_id': 'root-b'}),
        ])

    async def test_originating_run_can_move_queued_output_to_new_source(self):
        position = await self.hold_first_delivery()
        self.conversation.select('chat.bravo')
        position['context'] = {'root_id': 'root-b'}
        self.activate('second', 'chat.alpha', 'new-root-a')
        await self.flush()
        self.assertEqual(self.received, [
            ('chat.alpha', 'hold', {'root_id': 'root-a'}),
            ('chat.bravo', 'queued', {'root_id': 'root-b'}),
        ])

    async def test_originating_run_can_move_queued_output_to_new_thread(self):
        position = await self.hold_first_delivery()
        position['context'] = {'root_id': 'next-root-a'}
        await self.flush()
        self.assertEqual(self.received[-1], ('chat.alpha', 'queued', {'root_id': 'next-root-a'}))

    async def test_tool_events_are_enabled_per_source_and_default_off(self):
        def save_managed(**values):
            self.runtime.config.settings = self.settings.model_copy(update=values)

        self.runtime.control = SimpleNamespace(configuration=SimpleNamespace(save_managed=save_managed))
        self.activate('run', 'chat.alpha', 'root-a')
        self.conversation.process('tool.started', run_id='run', call_id='call', agent_id='main', name='default-off')
        await self.flush()
        self.assertEqual(self.tool_received, [])
        self.assertFalse(self.conversation.syncs_tool_events('chat.alpha'))
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        self.assertFalse(catalog['chat.alpha']['tool_events'])

        self.conversation.set_tool_events('chat.alpha', True)
        self.assertTrue(self.conversation.syncs_tool_events('chat.alpha'))
        self.assertFalse(self.conversation.syncs_tool_events('chat.bravo'))
        self.conversation.process('tool.started', run_id='run', call_id='call', agent_id='main', name='alpha-only')
        await self.flush()
        self.assertEqual(self.tool_received, [
            ('chat.alpha', 'tool.started', 'alpha-only', {'root_id': 'root-a'}),
        ])
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        self.assertTrue(catalog['chat.alpha']['tool_events'])
        self.assertFalse(catalog['chat.bravo']['tool_events'])

        self.activate('run', 'chat.bravo', 'root-b')
        self.conversation.process('tool.started', run_id='run', call_id='call', agent_id='main', name='bravo-blocked')
        await self.flush()
        self.assertEqual(len(self.tool_received), 1)
        self.conversation.set_tool_events('chat.bravo', True)
        self.conversation.process('tool.started', run_id='run', call_id='call', agent_id='main', name='bravo-allowed')
        await self.flush()
        self.assertEqual([(source, name) for source, _, name, _ in self.tool_received], [
            ('chat.alpha', 'alpha-only'),
            ('chat.bravo', 'bravo-allowed'),
        ])
        with self.assertRaises(ValueError):
            self.conversation.set_tool_events('chat.missing', True)
        with self.assertRaises(ValueError):
            self.conversation.set_tool_events('chat.alpha', 'yes')
        self.conversation.declare('plain', 'text', 'Text only', {'text': lambda packet: None})
        with self.assertRaises(ValueError):
            self.conversation.set_tool_events('plain.text', True)

    async def test_unavailable_route_never_redirects_to_another_source(self):
        position = await self.hold_first_delivery()
        position.update(source_id='chat.missing', context={})
        self.activate('second', 'chat.bravo', 'root-b')
        await self.flush()
        self.assertEqual(self.received, [('chat.alpha', 'hold', {'root_id': 'root-a'})])
        failed = self.runtime.store.one("SELECT status FROM deliveries WHERE target='chat.missing'")
        self.assertEqual(failed['status'], 'unavailable')

    async def test_explicit_message_delivers_during_silent_wake(self):
        position = self.activate('silent', 'chat.alpha', 'root-a')
        invocation = Invocation('silent', 'main', send_result_to_source=False,
                                metadata={'_reply_location': position})
        result = await Messaging(self.runtime).send(invocation, {'parts': [{'type': 'text', 'text': '主动消息'}]})
        await self.conversation.respond('自动回复', invocation=invocation, response_id='final')
        await self.conversation.notify('框架通知', source='model', invocation=invocation)
        await self.flush()

        self.assertTrue(result['submitted'])
        self.assertFalse(invocation.send_result_to_source)
        self.assertEqual(self.received, [('chat.alpha', '主动消息', {'root_id': 'root-a'})])
        row = self.runtime.store.one("SELECT meta FROM events WHERE uid=?", ('response:' + result['response_id'],))
        self.assertTrue(json.loads(row['meta'])['send_result_to_source'])
        row = self.runtime.store.one("SELECT meta FROM events WHERE uid='response:final'")
        self.assertFalse(json.loads(row['meta'])['send_result_to_source'])

    async def test_explicit_message_keeps_direct_delivery_target(self):
        self.runtime.deliveries = Mock()
        invocation = Invocation('silent', 'main', send_result_to_source=False,
                                metadata={'reply_target': 'chat:chosen'})
        part = {'type': 'text', 'text': '主动消息'}
        result = await Messaging(self.runtime).send(invocation, {'parts': [part]})
        self.runtime.deliveries.enqueue_part.assert_called_once_with(
            'chat:chosen', part, 'response:' + result['response_id'] + ':0')

    async def test_shell_wait_uses_same_delivery_policy_as_explicit_message(self):
        position = self.activate('silent', 'chat.alpha', 'root-a')
        invocation = Invocation('silent', 'main', send_result_to_source=False,
                                metadata={'_reply_location': position})
        runner = SimpleNamespace(job=AsyncMock(return_value={'status': 'running'}), validate_wait=Mock())
        self.runtime.workspace = SimpleNamespace(shell_runner=runner)
        await Workspace(self.runtime).shell_wait(invocation, {'id': 'task', 'message': '等待任务', 'wait_seconds': 0})
        await self.flush()
        self.assertEqual(self.received, [('chat.alpha', '等待任务', {'root_id': 'root-a'})])

    async def test_ignored_parenthesized_messages_skip_whole_delivery(self):
        self.settings.conversation.ignore_parenthesized_messages = True
        self.runtime.deliveries = Mock()
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})

        await self.conversation.respond([{'type': 'text', 'text': '  （睡着了）\n'}], invocation=invocation, response_id='ignored-final')
        await self.conversation.notify('()', source='model', invocation=invocation, response_id='ignored-notify')
        await self.conversation.respond([
            {'type': 'text', 'text': '(说明)'},
            {'type': 'image', 'url': 'https://example.com/a.png'},
        ], invocation=invocation, response_id='ignored-mixed')
        await self.conversation.respond([{'type': 'text', 'text': '正常消息'}], invocation=invocation, response_id='kept')
        target_invocation = Invocation('run', 'main', metadata={'reply_target': 'chat:chosen'})
        await self.conversation.respond([{'type': 'text', 'text': '（跳过）'}], invocation=target_invocation, response_id='ignored-target')
        await self.flush()

        self.assertEqual(self.received, [('chat.alpha', '正常消息', {'root_id': 'root-a'})])
        counts = self.runtime.store.one('SELECT count(*) AS n FROM deliveries')['n']
        self.assertEqual(counts, 1)
        for uid in ('response:ignored-final', 'ignored-notify', 'response:ignored-mixed', 'response:kept', 'response:ignored-target'):
            self.assertIsNotNone(self.runtime.store.one('SELECT id FROM events WHERE uid=?', (uid,)))
        self.runtime.deliveries.enqueue_part.assert_not_called()

    async def test_parenthesized_message_filter_rules(self):
        cases = {
            '()': True,
            '（睡着了）': True,
            '  (测试) \n': True,
            '（a）b': False,
            '(a）': False,
            '((a))': False,
            '(a) (b)': False,
            '（内部（含括号））': False,
            '正常消息': False,
        }
        for text, ignored in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.conversation.ignored_text({'type': 'text', 'text': text}), ignored)
        self.assertFalse(self.conversation.ignored_text({'type': 'image', 'url': 'https://example.com/a.png'}))
        self.assertFalse(self.settings.conversation.ignore_parenthesized_messages)

    async def test_similar_messages_deliver_when_setting_disabled(self):
        self.assertFalse(self.settings.conversation.ignore_similar_messages)
        self.assertEqual(self.settings.conversation.similar_message_threshold, 80)
        self.assertEqual(self.settings.conversation.similar_message_window_seconds, 60)
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})
        with patch('sakubot.conversation.time.time', return_value=1000.0):
            await self.conversation.respond('重复消息', invocation=invocation, response_id='one')
            await self.conversation.respond('重复消息', invocation=invocation, response_id='two')
        await self.flush()
        self.assertEqual(self.received, [
            ('chat.alpha', '重复消息', {'root_id': 'root-a'}),
            ('chat.alpha', '重复消息', {'root_id': 'root-a'}),
        ])

    async def test_similar_adjacent_text_messages_skip_whole_delivery(self):
        self.settings.conversation.ignore_similar_messages = True
        self.runtime.deliveries = Mock()
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})
        target_invocation = Invocation('run', 'main', metadata={'reply_target': 'chat:chosen'})
        with patch('sakubot.conversation.time.time', return_value=1000.0):
            await self.conversation.respond('任务已经完成了', invocation=invocation, response_id='first')
            await self.conversation.respond('任务已经完成啦', invocation=invocation, response_id='similar')
            await self.conversation.notify('任务已经完成了', source='model', invocation=invocation, response_id='similar-notify')
            await self.conversation.respond('任务已经完成了', invocation=target_invocation, response_id='similar-target')
            await self.conversation.respond('现在需要检查这个问题', invocation=invocation, response_id='different')
        await self.flush()

        self.assertEqual(self.received, [
            ('chat.alpha', '任务已经完成了', {'root_id': 'root-a'}),
            ('chat.alpha', '现在需要检查这个问题', {'root_id': 'root-a'}),
        ])
        self.assertEqual(self.runtime.store.one('SELECT count(*) AS n FROM deliveries')['n'], 2)
        for uid in ('response:first', 'response:similar', 'similar-notify', 'response:similar-target', 'response:different'):
            self.assertIsNotNone(self.runtime.store.one('SELECT id FROM events WHERE uid=?', (uid,)))
        self.runtime.deliveries.enqueue_part.assert_not_called()
        stored = self.runtime.store.kv_get(self.conversation.TEXT_DELIVERY_KEY)
        self.assertEqual(stored, {'text': '现在需要检查这个问题', 'at': 1000.0})

    async def test_similar_message_threshold_and_time_window_are_configurable(self):
        self.settings.conversation.ignore_similar_messages = True
        self.settings.conversation.similar_message_threshold = 90
        self.settings.conversation.similar_message_window_seconds = 30
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})
        with patch('sakubot.conversation.time.time') as clock:
            clock.return_value = 100.0
            await self.conversation.respond('任务已经完成了', invocation=invocation, response_id='base')
            clock.return_value = 110.0
            await self.conversation.respond('任务已经完成', invocation=invocation, response_id='threshold-skip')
            self.settings.conversation.similar_message_threshold = 95
            await self.conversation.respond('任务已经完成', invocation=invocation, response_id='threshold-kept')
            clock.return_value = 141.0
            await self.conversation.respond('任务已经完成', invocation=invocation, response_id='window-kept')
            clock.return_value = 150.0
            await self.conversation.respond('任务已经完成', invocation=invocation, response_id='window-skip')
        await self.flush()

        self.assertEqual(self.received, [
            ('chat.alpha', '任务已经完成了', {'root_id': 'root-a'}),
            ('chat.alpha', '任务已经完成', {'root_id': 'root-a'}),
            ('chat.alpha', '任务已经完成', {'root_id': 'root-a'}),
        ])
        self.assertEqual(self.runtime.store.one('SELECT count(*) AS n FROM deliveries')['n'], 3)
        for uid in ('response:base', 'response:threshold-skip', 'response:threshold-kept',
                    'response:window-kept', 'response:window-skip'):
            self.assertIsNotNone(self.runtime.store.one('SELECT id FROM events WHERE uid=?', (uid,)))

    async def test_similar_message_only_compares_adjacent_text_deliveries(self):
        self.settings.conversation.ignore_similar_messages = True
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})
        with patch('sakubot.conversation.time.time', return_value=1000.0):
            await self.conversation.respond('同样的文字', invocation=invocation, response_id='a1')
            await self.conversation.respond('完全不同的内容', invocation=invocation, response_id='b')
            await self.conversation.respond('同样的文字', invocation=invocation, response_id='a2')
            await self.conversation.respond(
                [{'type': 'image', 'url': 'https://example.com/a.png'}], invocation=invocation, response_id='image')
            await self.conversation.respond('同样的文字', invocation=invocation, response_id='a3')
        await self.flush()

        self.assertEqual([text for _, text, _ in self.received],
                         ['同样的文字', '完全不同的内容', '同样的文字', '同样的文字'])
        self.assertEqual(self.conversation.delivery_text([
            {'type': 'text', 'text': ' 第一段 '}, {'type': 'text', 'text': ' 第二段 '},
        ]), '第一段\n第二段')
        self.assertIsNone(self.conversation.delivery_text([
            {'type': 'text', 'text': ' 第一段 '}, {'type': 'image', 'url': 'https://example.com/a.png'},
        ]))

    async def test_last_text_delivery_persists_across_conversation_instances(self):
        self.settings.conversation.ignore_similar_messages = True
        position = self.activate('run', 'chat.alpha', 'root-a')
        invocation = Invocation('run', 'main', metadata={'_reply_location': position})
        with patch('sakubot.conversation.time.time', return_value=1000.0):
            await self.conversation.respond('持久化消息', invocation=invocation, response_id='persisted')
        self.assertEqual(self.runtime.store.kv_get(self.conversation.TEXT_DELIVERY_KEY),
                         {'text': '持久化消息', 'at': 1000.0})

        reloaded = Conversation(self.runtime)
        reloaded.publish = Mock()
        route = {'run_id': 'run', 'delivery_target': '', 'send_to_source': True, 'position': None}
        with patch('sakubot.conversation.time.time', return_value=1005.0):
            reloaded.deliver([{'type': 'text', 'text': '持久化消息'}], 'reloaded-skip', route)
        reloaded.publish.assert_not_called()
        with patch('sakubot.conversation.time.time', return_value=1061.0):
            reloaded.deliver([{'type': 'text', 'text': '持久化消息'}], 'reloaded-keep', route)
        reloaded.publish.assert_called_once()
