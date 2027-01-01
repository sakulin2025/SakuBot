import asyncio
import json
import tempfile
import unittest
from tests.plugin_repositories import plugin as fixture_plugin
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sakubot.config import Settings
from sakubot.conversation import Conversation, DeliveryRejected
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
        self.image_received = []
        self.tool_received = []
        self.failed_deliveries = []
        self.fail_sources = set()
        self.fail_parts = set()

        def receiver(source, field):
            async def receive(packet):
                if source in self.fail_sources or (source, packet['type']) in self.fail_parts:
                    self.failed_deliveries.append((source, packet['type'],
                        packet.get('text', packet.get('url', '')), packet['reply_context']))
                    raise DeliveryRejected('delivery failed')
                if field == 'received' and packet['text'] == 'hold':
                    self.blocked.set()
                    await self.release.wait()
                if field == 'received':
                    getattr(self, field).append((source, packet['text'], packet['reply_context']))
                elif field == 'image_received':
                    getattr(self, field).append((source, packet['url'], packet['reply_context']))
                else:
                    getattr(self, field).append((source, packet['event'], packet.get('name'), packet['reply_context']))
            return receive

        for name in ('alpha', 'bravo'):
            self.conversation.declare('chat', name, name, {
                'text': receiver('chat.' + name, 'received'),
                'image': receiver('chat.' + name, 'image_received'),
                'tool': receiver('chat.' + name, 'tool_received'),
            })

    def declare_builtin_web(self):
        from sakubot.conversation import BUILTIN_WEB_SOURCE
        self.builtin_received = []
        messaging = Messaging(self.runtime)
        messaging.skill_handler = Mock()
        messaging.setup()
        return BUILTIN_WEB_SOURCE

    def enable_fallback(self, *identifiers):
        self.settings.conversation_source_trust.update(dict.fromkeys(identifiers, True))
        self.settings.conversation_source_fallback = {
            **self.settings.conversation_source_fallback,
            **{identifier: True for identifier in identifiers},
        }

    def declare_extra(self, name, *, fallback=False, availability=None):
        identifier = 'chat.' + name
        if fallback:
            self.settings.conversation_source_trust[identifier] = True

        async def receive(packet):
            if identifier in self.fail_sources or (identifier, packet['type']) in self.fail_parts:
                self.failed_deliveries.append((identifier, packet['type'],
                    packet.get('text', packet.get('url', '')), packet['reply_context']))
                raise DeliveryRejected('delivery failed')
            if packet['type'] == 'image':
                self.image_received.append((identifier, packet['url'], packet['reply_context']))
            elif packet['type'] == 'text':
                self.received.append((identifier, packet['text'], packet['reply_context']))
            else:
                self.tool_received.append((identifier, packet['event'], packet.get('name'), packet['reply_context']))

        return self.conversation.declare('chat', name, name.title(),
            {'text': receive, 'image': receive, 'tool': receive},
            availability=availability, fallback=fallback)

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

    async def test_durable_delivery_updates_source_last_used_at(self):
        self.runtime.store.kv_set('conversation.current', 'chat.alpha')
        self.runtime.store.kv_set('conversation.source_last_used', {})
        self.assertIsNone(self.conversation.last_used_at('chat.alpha'))
        self.conversation.publish('text', response_id='delivery', run_id='', text='hello')
        await self.flush()
        self.assertEqual(self.received, [('chat.alpha', 'hello', {})])
        self.assertIsNotNone(self.conversation.last_used_at('chat.alpha'))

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

    async def test_send_offline_then_query_default_reply(self):
        self.activate('run', 'chat.alpha', 'root')
        self.conversation.sources['chat.alpha']['availability'] = lambda: {'available': False, 'reason': 'QQ 账号离线'}
        inv = Invocation('run', 'main', metadata={'_manual_source_change': True})
        messaging = Messaging(self.runtime)
        result = await messaging.send(inv, {'parts': [{'type': 'text', 'text': 'test'}]})
        self.assertEqual(result['status'], 'unavailable')
        self.assertFalse(result['delivered'])
        self.assertEqual(result['reason'], 'QQ 账号离线')
        response = await self.conversation.respond('default', invocation=inv)
        page = await messaging.deliveries(inv, {'source_id': 'chat.alpha', 'limit': 1})
        self.assertTrue(page['has_more'])
        self.assertEqual(page['items'][0]['response_id'], response)
        page = await messaging.deliveries(inv, {'response_id': result['response_id'], 'status': 'unavailable'})
        self.assertEqual(page['items'], result['attempts'])
        self.assertNotIn('text', page['items'][0])

    async def test_receipt_fallback_and_second_send(self):
        self.enable_fallback('chat.bravo')
        self.activate('run', 'chat.alpha', 'root')
        self.fail_sources.add('chat.alpha')
        inv = Invocation('run', 'main')
        messaging = Messaging(self.runtime)
        result = await messaging.send(inv, {'parts': [{'type': 'text', 'text': 'test'}]})
        self.assertEqual(result['status'], 'sent')
        self.assertEqual([a['status'] for a in result['attempts']], ['failed', 'sent'])
        self.assertEqual(result['attempts'][0]['reason'], 'delivery failed')
        self.fail_parts.add(('chat.bravo', 'image'))
        result = await messaging.send(inv, {'parts': [{'type': 'text', 'text': 'next'},
            {'type': 'image', 'url': 'https://example.org/image'}]})
        self.assertEqual(result['status'], 'partial')
        self.assertFalse(result['delivered'])

    async def test_fixed_reply_receipt(self):
        from sakubot.delivery import Deliveries
        self.runtime.deliveries = Deliveries(self.runtime)
        self.runtime.registry.inflight = {}
        self.runtime.deliveries.declare('chat', 'adapter', AsyncMock(return_value={}),
            lambda target: True, lambda: {'available': True})
        inv = Invocation('fixed', 'main', metadata={'reply_target': 'fixed-target'})
        worker = asyncio.create_task(self.runtime.deliveries.worker())
        try:
            result = await Messaging(self.runtime).send(inv, {'parts': [{'type': 'text', 'text': 'test'}]})
            self.assertEqual(result['status'], 'sent')
            self.assertEqual(result['attempts'][0]['part_index'], 0)
            self.assertEqual(result['attempts'][0]['source_id'], 'fixed-target')
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_uncertain_receipt_omits_exception_details(self):
        self.activate('run', 'chat.alpha', 'root')
        self.conversation.sources['chat.alpha']['handlers']['text'] = AsyncMock(side_effect=RuntimeError('secret'))
        result = await Messaging(self.runtime).send(Invocation('run', 'main'),
            {'parts': [{'type': 'text', 'text': 'test'}]})
        self.assertEqual(result['status'], 'uncertain')
        self.assertNotIn('secret', str(result))

    async def test_web_only_receipt(self):
        web = self.declare_builtin_web()
        self.activate('run', web, '')
        result = await Messaging(self.runtime).send(Invocation('run', 'main'),
            {'parts': [{'type': 'text', 'text': 'local'}]})
        self.assertEqual(result['status'], 'web_only')
        self.assertEqual(result['attempts'], [])

    async def test_explicit_message_delivers_during_silent_wake(self):
        position = self.activate('silent', 'chat.alpha', 'root-a')
        invocation = Invocation('silent', 'main', send_result_to_source=False,
                                metadata={'_reply_location': position})
        result = await Messaging(self.runtime).send(invocation, {'parts': [{'type': 'text', 'text': '主动消息'}]})
        await self.conversation.respond('自动回复', invocation=invocation, response_id='final')
        await self.conversation.notify('框架通知', source='model', invocation=invocation)
        await self.flush()

        self.assertTrue(result['submitted'])
        self.assertTrue(result['delivered'])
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
        self.runtime.deliveries.enqueue_part.assert_called_once_with(
            'chat:chosen', {'type': 'text', 'text': '任务已经完成了'}, 'response:similar-target:0')
        scope = self.conversation.delivery_scope(self.conversation.output_route(invocation))
        self.assertEqual(self.conversation.text_history()[scope], {'text': '现在需要检查这个问题', 'at': 1000.0})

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
        scope = self.conversation.delivery_scope(self.conversation.output_route(invocation))
        self.assertEqual(self.conversation.text_history()[scope], {'text': '持久化消息', 'at': 1000.0})

        reloaded = Conversation(self.runtime)
        reloaded.publish = Mock(return_value=['sent'])
        route = {'run_id': 'run', 'delivery_target': '', 'send_to_source': True, 'position': None}
        with patch('sakubot.conversation.time.time', return_value=1005.0):
            await reloaded.deliver([{'type': 'text', 'text': '持久化消息'}], 'reloaded-skip', route)
        reloaded.publish.assert_not_called()
        with patch('sakubot.conversation.time.time', return_value=1061.0):
            await reloaded.deliver([{'type': 'text', 'text': '持久化消息'}], 'reloaded-keep', route)
        reloaded.publish.assert_called_once()

    async def test_temporary_restore_does_not_redirect_queued_replies(self):
        from sakubot.wake_routing import activate, restore_temporary
        self.conversation.select('chat.alpha')
        event = self.runtime.store.event('wake', 'chat', 'temp', target='main',
            meta={'conversation_source': 'chat.bravo', 'temporary_wake': True,
                  'reply_context': {'root_id': 'thread'}})
        inv = Invocation('temp', 'main', metadata={'wake_events': [event]})
        self.runtime.current_run = {'id': 'temp'}
        activate(self.runtime, event, inv)
        for text in ('first', 'second'):
            await self.conversation.respond(text, invocation=inv)
        restore_temporary(self.runtime, inv)
        await self.flush()
        self.assertEqual(self.received, [('chat.bravo', text, {'root_id': 'thread'})
                                        for text in ('first', 'second')])
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')

    async def test_similarity_scoped_by_source_and_thread(self):
        self.settings.conversation.ignore_similar_messages = True
        self.runtime.store.kv_set(self.conversation.TEXT_DELIVERY_KEY, {'text': 'same', 'at': 1})
        for source, root in [('alpha', 'one'), ('bravo', 'one'), ('alpha', 'two'), ('alpha', 'one')]:
            position = self.activate('run', 'chat.' + source, root)
            inv = Invocation('run', 'main', metadata={'_reply_location': position})
            await self.conversation.respond('same', invocation=inv)
        self.assertEqual([(s, c['root_id']) for s, _, c in self.received],
                         [('chat.alpha', 'one'), ('chat.bravo', 'one'), ('chat.alpha', 'two')])

    async def test_explicit_target_requires_confirmed_delivery(self):
        from sakubot.delivery import Deliveries
        self.runtime.deliveries = Deliveries(self.runtime)
        self.settings.conversation.ignore_similar_messages = True
        for i, target in enumerate(['a', 'a', 'b', 'a']):
            await self.conversation.respond('same', delivery_target=target, response_id=str(i))
            status = 'uncertain' if i == 0 else 'sent'
            self.runtime.store.execute('UPDATE deliveries SET status=? WHERE id=?',
                                       (status, f'response:{i}:0'))
        self.assertEqual([row['target'] for row in self.runtime.store.rows(
            'SELECT target FROM deliveries ORDER BY rowid')], ['a', 'a', 'b'])

    async def test_long_text_only_filters_exact_matches(self):
        self.settings.conversation.ignore_similar_messages = True
        self.conversation.select('chat.alpha')
        text = 'a' * 6000
        with patch('sakubot.conversation.SequenceMatcher') as matcher:
            for value in (text, text, text + 'b', 'a', 'a' * 100):
                await self.conversation.respond(value)
            matcher.assert_not_called()
        self.assertEqual([v for _, v, _ in self.received], [text, text + 'b', 'a', 'a' * 100])

    async def test_uncertain_does_not_fallback_or_suppress_retry(self):
        self.settings.conversation.ignore_similar_messages = True
        self.enable_fallback('chat.bravo')
        self.conversation.select('chat.alpha')
        handlers = self.conversation.sources['chat.alpha']['handlers']
        with patch.dict(handlers, text=AsyncMock(side_effect=TimeoutError())):
            await self.conversation.respond('retry')
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(self.runtime.store.one('SELECT status FROM deliveries')['status'], 'uncertain')
        await self.conversation.respond('retry')
        self.assertEqual(self.received, [('chat.alpha', 'retry', {})])

    async def test_rejected_delivery_only_records_successful_fallback_scope(self):
        self.settings.conversation.ignore_similar_messages = True
        self.enable_fallback('chat.bravo')
        self.conversation.select('chat.alpha')
        self.fail_sources.add('chat.alpha')
        await self.conversation.respond('same')
        await self.conversation.respond('same')
        self.fail_sources.clear()
        self.conversation.select('chat.alpha')
        await self.conversation.respond('same')
        self.assertEqual(self.received, [('chat.bravo', 'same', {}), ('chat.alpha', 'same', {})])

    async def test_thread_identity_ignores_mattermost_post_id(self):
        self.settings.conversation.ignore_similar_messages = True
        position = self.activate('run', 'chat.alpha', 'thread')
        inv = Invocation('run', 'main', metadata={'_reply_location': position})
        for post_id in ('one', 'two'):
            position['context'].update(kind='mattermost_thread', channel_id='channel', post_id=post_id)
            await self.conversation.respond('same', invocation=inv)
        self.assertEqual(len(self.received), 1)

    async def test_mixed_rejected_and_uncertain_parts_stop_fallback(self):
        self.enable_fallback('chat.bravo')
        self.conversation.select('chat.alpha')
        self.fail_parts.add(('chat.alpha', 'image'))
        handlers = self.conversation.sources['chat.alpha']['handlers']
        with patch.dict(handlers, text=AsyncMock(side_effect=TimeoutError())):
            await self.conversation.respond([{'type': 'text', 'text': 'test'},
                                             {'type': 'image', 'url': 'https://example.com/image'}])
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual([r['status'] for r in self.runtime.store.rows(
            'SELECT status FROM deliveries ORDER BY rowid')], ['uncertain', 'failed'])

    async def test_uncertain_fallback_stops_chain(self):
        self.fail_sources.add('chat.alpha')
        self.enable_fallback('chat.bravo')
        self.declare_extra('charlie', fallback=True)
        self.conversation.select('chat.alpha')
        handlers = self.conversation.sources['chat.bravo']['handlers']
        with patch.dict(handlers, text=AsyncMock(side_effect=RuntimeError())):
            await self.conversation.respond('retry')
        self.assertEqual(self.received, [])
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual([r['status'] for r in self.runtime.store.rows(
            'SELECT status FROM deliveries ORDER BY rowid')], ['failed', 'uncertain'])

    async def test_builtin_web_source_is_fixed_and_cannot_be_faked(self):
        from sakubot.conversation import BUILTIN_WEB_SOURCE
        self.declare_builtin_web()
        self.settings.conversation_source_trust[BUILTIN_WEB_SOURCE] = False
        self.settings.conversation_source_tool_events[BUILTIN_WEB_SOURCE] = False
        self.settings.conversation_source_fallback[BUILTIN_WEB_SOURCE] = False
        item = {row['id']: row for row in self.conversation.catalog()['items']}[BUILTIN_WEB_SOURCE]
        self.assertEqual((item['name'], item['builtin'], item['available']), ('网页', True, True))
        self.assertTrue(item['trusted'])
        self.assertTrue(item['tool_events'])
        self.assertTrue(item['fallback'])
        self.assertEqual(set(item['capabilities']), {
            'text', 'image', 'video', 'file', 'audio', 'stream', 'tool', 'lifecycle'})
        with self.assertRaises(ValueError):
            self.conversation.set_trust(BUILTIN_WEB_SOURCE, False)
        with self.assertRaises(ValueError):
            self.conversation.set_tool_events(BUILTIN_WEB_SOURCE, False)
        with self.assertRaises(ValueError):
            self.conversation.set_fallback(BUILTIN_WEB_SOURCE, False)
        fake_handlers = {kind: (lambda packet: None) for kind in (
            'text', 'image', 'video', 'file', 'audio', 'stream', 'tool', 'lifecycle')}
        with self.assertRaises(ValueError):
            self.conversation.declare('messaging', 'web', '伪造', {'text': lambda packet: None})
        with self.assertRaises(ValueError):
            self.conversation.declare('messaging', 'web', '伪造', fake_handlers, builtin=True, sink=True)
        with self.assertRaises(ValueError):
            self.conversation.declare('chat', 'web', '伪造', {'text': lambda packet: None}, builtin=True, sink=True)
        with self.assertRaises(ValueError):
            self.conversation.declare('chat', 'sink', '伪造', {'text': lambda packet: None}, sink=True)
        with self.assertRaises(ValueError):
            self.conversation.declare('messaging', 'web', '伪造', {'text': lambda packet: None}, builtin=True)
        with self.assertRaises(ValueError):
            self.conversation._declare_builtin_web(fake_handlers)
        with self.assertRaises(ValueError):
            self.conversation.remove('messaging', 'web')
        item = {row['id']: row for row in self.conversation.catalog()['items']}[BUILTIN_WEB_SOURCE]
        self.assertEqual(item['name'], '网页')
        self.assertTrue(item['builtin'] and item['trusted'] and item['tool_events'] and item['fallback'])

    async def test_builtin_web_delivery_and_publish_are_silent_noops(self):
        from sakubot.conversation import BUILTIN_WEB_SOURCE
        self.declare_builtin_web()
        self.settings.conversation.ignore_similar_messages = True
        position = self.activate('web-noop', BUILTIN_WEB_SOURCE, 'root-web')
        invocation = Invocation('web-noop', 'main', metadata={'_reply_location': position})
        self.assertEqual(self.conversation.publish('text', response_id='p1', run_id='web-noop',
                                                   text='透明过程', wait=True), ['sent'])
        self.assertEqual(self.conversation.publish('tool', response_id='p2', run_id='web-noop',
                                                   event='tool.completed', wait=True), ['sent'])
        await self.conversation.respond('透明回复', invocation=invocation, response_id='web-reply')
        await self.conversation.notify('透明通知', source='model', invocation=invocation, response_id='web-notify')
        self.assertEqual(self.builtin_received, [])
        self.assertEqual(self.received, [])
        self.assertEqual(self.failed_deliveries, [])
        self.assertTrue(self.conversation.sources[BUILTIN_WEB_SOURCE]['queue'].empty())
        self.assertIsNone(self.conversation.sources[BUILTIN_WEB_SOURCE]['worker'])
        self.assertEqual(self.runtime.store.rows('SELECT id FROM deliveries'), [])
        self.assertIsNone(self.runtime.store.kv_get(self.conversation.TEXT_DELIVERY_KEY))
        self.assertIsNotNone(self.runtime.store.one("SELECT id FROM events WHERE uid='response:web-reply'"))
        self.assertIsNotNone(self.runtime.store.one("SELECT id FROM events WHERE uid='web-notify'"))

        baseline = {'text': '保留基线', 'at': 1.0}
        self.runtime.store.kv_set(self.conversation.TEXT_DELIVERY_KEY, baseline)
        self.conversation._invalid_sources.add('chat.alpha')
        route = {'run_id': '', 'delivery_target': BUILTIN_WEB_SOURCE, 'send_to_source': True, 'position': None}
        await self.conversation.deliver([{'type': 'text', 'text': '保留基线'}], 'direct-sink', route)
        dispatch = Mock()
        self.runtime.deliveries = dispatch
        await self.conversation.deliver([{'type': 'text', 'text': '固定空壳'}], 'explicit-sink',
                                         {'run_id': '', 'delivery_target': BUILTIN_WEB_SOURCE,
                                          'send_to_source': True, 'position': {'source_id': 'chat.alpha', 'context': {}}})
        self.assertEqual(self.runtime.store.kv_get(self.conversation.TEXT_DELIVERY_KEY), baseline)
        self.assertEqual(self.conversation._invalid_sources, {'chat.alpha'})
        self.assertEqual(self.runtime.store.rows('SELECT id FROM deliveries'), [])
        dispatch.enqueue_part.assert_not_called()

    async def test_fallback_sorts_builtin_web_last_and_can_succeed_as_sink(self):
        builtin = self.declare_builtin_web()
        self.declare_extra('charlie', fallback=True)
        self.enable_fallback('chat.bravo')
        self.runtime.store.kv_set('conversation.source_last_used', {
            builtin: 999.0, 'chat.charlie': 200.0, 'chat.bravo': 100.0,
        })
        self.assertEqual(self.conversation.fallback_candidates(set()),
                         ['chat.charlie', 'chat.bravo', builtin])
        self.assertEqual(self.conversation.fallback_candidates({'chat.charlie'}),
                         ['chat.bravo', builtin])

        self.fail_sources.update({'chat.alpha', 'chat.bravo', 'chat.charlie'})
        self.conversation.set_last_wake_source('chat.alpha')
        position = self.activate('run-sink-fallback', 'chat.alpha', 'root-a')
        invocation = Invocation('run-sink-fallback', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('保底回复', invocation=invocation, response_id='sink-fallback')
        self.assertEqual(self.received, [])
        self.assertEqual(self.builtin_received, [])
        self.assertEqual(self.failed_deliveries, [
            ('chat.alpha', 'text', '保底回复', {'root_id': 'root-a'}),
            ('chat.charlie', 'text', '保底回复', {}),
            ('chat.bravo', 'text', '保底回复', {}),
        ])
        self.assertEqual(self.conversation.current_source(), builtin)
        self.assertEqual(position, {'source_id': builtin, 'context': {}})
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertTrue({'chat.alpha', 'chat.bravo', 'chat.charlie'} <= self.conversation._invalid_sources)
        rows = self.runtime.store.rows('SELECT target,status FROM deliveries ORDER BY rowid')
        self.assertEqual([(row['target'], row['status']) for row in rows],
                         [('chat.alpha', 'failed'), ('chat.charlie', 'failed'), ('chat.bravo', 'failed')])

    async def test_web_chat_send_uses_builtin_temporary_wake_and_isolates_external_source(self):
        from sakubot.chat import Chat
        from sakubot.wake_routing import activate, restore_temporary
        self.settings.enabled = True
        builtin = self.declare_builtin_web()
        self.enable_fallback('chat.alpha', 'chat.bravo')
        self.settings.conversation.source_change_enabled = True
        self.runtime.agents = SimpleNamespace(snapshot=Mock())

        async def emit(kind, source, content, **kwargs):
            meta = {**kwargs['meta'], 'send_result_to_source': kwargs.get('send_result_to_source', True),
                    'insertion_mode': kwargs.get('insertion', 'queue')}
            return self.runtime.store.event(kind, source, content, actor=kwargs.get('actor', ''),
                label=kwargs.get('label', ''), target=kwargs.get('target', 'main'),
                meta=meta, uid=kwargs.get('uid'), priority=kwargs.get('priority', 20))
        self.runtime.emit = emit
        chat = Chat(self.runtime)
        sent = await chat.send('来自网页', 'client-1')
        row = sent['message']
        self.assertFalse(sent['duplicate'])
        self.assertEqual(row['role'], 'user')
        self.assertEqual(row['source'], 'messaging')
        self.assertEqual(row['uid'], 'main-source:messaging.web:web-chat:client-1')
        self.assertEqual(row['client_id'], 'client-1')
        data = row['meta']
        self.assertEqual(data['conversation_source'], builtin)
        self.assertTrue(data['source_trusted_at_receive'])
        self.assertTrue(data['temporary_wake'])
        self.assertEqual(data['insertion_mode'], 'queue')
        self.assertEqual((data['channel'], data['source_label']), ('web', '网页'))
        duplicate = await chat.send('重复提交', 'client-1')
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(duplicate['message']['id'], row['id'])

        legacy = self.runtime.store.event('wake', 'web-chat', '旧消息', target='main',
                                          uid='web-chat:legacy', meta={'role': 'user'})
        old = await chat.send('旧重复', 'legacy')
        self.assertTrue(old['duplicate'])
        self.assertEqual(old['message']['id'], legacy['id'])
        self.assertEqual(old['message']['client_id'], 'legacy')

        meta_only = self.runtime.store.event('wake', 'messaging', '元数据去重', target='main',
            uid='future-layout:legacy-like', meta={'role': 'user', 'channel': 'web', 'client_id': 'client-meta'})
        duplicate_meta = await chat.send('元数据重复', 'client-meta')
        self.assertTrue(duplicate_meta['duplicate'])
        self.assertEqual(duplicate_meta['message']['id'], meta_only['id'])
        self.assertEqual(duplicate_meta['message']['client_id'], 'client-meta')

        stored = self.runtime.store.one('SELECT * FROM events WHERE id=?', (row['id'],))
        invocation = Invocation('web-run', 'main', metadata={'wake_events': [stored]})
        self.runtime.current_run = {'id': 'web-run'}
        self.conversation.select('chat.alpha')
        self.conversation.set_last_wake_source('chat.alpha')
        alpha_used = self.conversation.last_used_at('chat.alpha')
        activated = activate(self.runtime, stored, invocation)
        self.assertNotIn('source_change_notice', json.loads(activated['meta']))
        self.assertEqual(self.conversation.current_source(), builtin)
        self.assertEqual(invocation.metadata['_reply_location'], {'source_id': builtin, 'context': {}})
        await self.conversation.respond('网页最终回复', invocation=invocation, response_id='web-final')
        await Messaging(self.runtime).send(invocation, {'parts': [{'type': 'text', 'text': '网页主动发送'}]})
        self.conversation.process('tool.completed', run_id='web-run', call_id='call-1',
                                  agent_id='main', name='demo', output='ok')
        self.assertEqual(self.received, [])
        self.assertEqual(self.builtin_received, [])
        self.assertEqual(self.failed_deliveries, [])
        self.assertEqual(self.runtime.store.rows('SELECT id FROM deliveries'), [])
        self.assertEqual(self.conversation._invalid_sources, set())
        self.assertTrue(restore_temporary(self.runtime, invocation))
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_used_at('chat.alpha'), alpha_used)
        self.assertEqual(invocation.metadata['_reply_location'], {'source_id': 'chat.alpha', 'context': {}})

    async def test_first_delivery_failure_switches_fallback_without_notice(self):
        self.enable_fallback('chat.bravo')
        self.settings.conversation.source_change_enabled = True
        self.fail_sources.add('chat.alpha')
        self.conversation.set_last_wake_source('chat.alpha')
        position = self.activate('run-fallback', 'chat.alpha', 'root-a')
        invocation = Invocation('run-fallback', 'main', metadata={'_reply_location': position})
        response_id = await self.conversation.respond('需要重试', invocation=invocation, response_id='fallback-ok')
        self.assertEqual(response_id, 'fallback-ok')
        self.assertEqual(self.received, [('chat.bravo', '需要重试', {})])
        self.assertEqual(self.failed_deliveries,
                         [('chat.alpha', 'text', '需要重试', {'root_id': 'root-a'})])
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(position, {'source_id': 'chat.bravo', 'context': {}})
        self.assertEqual(invocation.metadata['_reply_location'], position)
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertIn('chat.alpha', self.conversation._invalid_sources)
        self.assertNotIn('chat.bravo', self.conversation._invalid_sources)
        self.assertFalse(invocation.metadata.get('_pending_source_notices'))
        self.assertEqual(self.runtime.store.rows("SELECT id FROM events WHERE kind='source_change'"), [])
        rows = self.runtime.store.rows("SELECT target,status FROM deliveries ORDER BY rowid")
        self.assertEqual([(row['target'], row['status']) for row in rows],
                         [('chat.alpha', 'failed'), ('chat.bravo', 'sent')])

    async def test_fallback_candidates_order_by_last_used_desc_with_unknown_last(self):
        for name in ('charlie', 'delta', 'echo'):
            self.declare_extra(name, fallback=True)
        self.enable_fallback('chat.bravo')
        self.runtime.store.kv_set('conversation.source_last_used', {
            'chat.alpha': 50.0, 'chat.bravo': 100.0, 'chat.charlie': 300.0, 'chat.echo': 100.0,
        })
        self.assertEqual(self.conversation.fallback_candidates(set()),
                         ['chat.charlie', 'chat.bravo', 'chat.echo', 'chat.delta'])
        self.assertEqual(self.conversation.fallback_candidates({'chat.charlie'}),
                         ['chat.bravo', 'chat.echo', 'chat.delta'])

    async def test_multipart_partial_success_counts_as_first_delivery_success(self):
        self.enable_fallback('chat.bravo')
        self.fail_parts.add(('chat.alpha', 'image'))
        position = self.activate('run-partial', 'chat.alpha', 'root-a')
        invocation = Invocation('run-partial', 'main', metadata={'_reply_location': position})
        await self.conversation.respond([
            {'type': 'text', 'text': '文字成功'},
            {'type': 'image', 'url': 'https://example.com/a.png'},
        ], invocation=invocation, response_id='partial')
        self.assertEqual(self.received, [('chat.alpha', '文字成功', {'root_id': 'root-a'})])
        self.assertEqual(self.failed_deliveries,
                         [('chat.alpha', 'image', 'https://example.com/a.png', {'root_id': 'root-a'})])
        self.assertEqual(self.image_received, [])
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertNotIn('chat.alpha', self.conversation._invalid_sources)

    async def test_multipart_all_failed_retries_whole_group_on_fallback(self):
        self.enable_fallback('chat.bravo')
        self.fail_sources.add('chat.alpha')
        position = self.activate('run-multipart', 'chat.alpha', 'root-a')
        invocation = Invocation('run-multipart', 'main', metadata={'_reply_location': position})
        await self.conversation.respond([
            {'type': 'text', 'text': '整组文字'},
            {'type': 'image', 'url': 'https://example.com/a.png'},
        ], invocation=invocation, response_id='multipart')
        self.assertEqual(self.failed_deliveries, [
            ('chat.alpha', 'text', '整组文字', {'root_id': 'root-a'}),
            ('chat.alpha', 'image', 'https://example.com/a.png', {'root_id': 'root-a'}),
        ])
        self.assertEqual(self.received, [('chat.bravo', '整组文字', {})])
        self.assertEqual(self.image_received, [('chat.bravo', 'https://example.com/a.png', {})])
        self.assertIn('chat.alpha', self.conversation._invalid_sources)
        self.assertNotIn('chat.bravo', self.conversation._invalid_sources)

    async def test_later_delivery_failure_after_success_does_not_fallback(self):
        self.enable_fallback('chat.bravo')
        position = self.activate('run-later', 'chat.alpha', 'root-a')
        invocation = Invocation('run-later', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('第一次', invocation=invocation, response_id='first-ok')
        self.assertEqual(self.received, [('chat.alpha', '第一次', {'root_id': 'root-a'})])
        self.fail_sources.add('chat.alpha')
        await self.conversation.respond('第二次失败', invocation=invocation, response_id='later-fail')
        await self.flush()
        self.assertEqual(self.received, [('chat.alpha', '第一次', {'root_id': 'root-a'})])
        self.assertEqual(self.failed_deliveries,
                         [('chat.alpha', 'text', '第二次失败', {'root_id': 'root-a'})])
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')

    async def test_unavailable_fallback_is_skipped_without_invalidating(self):
        self.declare_extra('charlie', fallback=True,
            availability=lambda: {'available': False, 'reason': '离线'})
        self.declare_extra('delta', fallback=True)
        self.runtime.store.kv_set('conversation.source_last_used', {
            'chat.charlie': 300.0, 'chat.delta': 200.0,
        })
        self.fail_sources.add('chat.alpha')
        position = self.activate('run-skip', 'chat.alpha', 'root-a')
        invocation = Invocation('run-skip', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('跳过离线', invocation=invocation, response_id='skip')
        self.assertEqual(self.received, [('chat.delta', '跳过离线', {})])
        self.assertEqual(self.failed_deliveries,
                         [('chat.alpha', 'text', '跳过离线', {'root_id': 'root-a'})])
        self.assertNotIn('chat.charlie', self.conversation._invalid_sources)
        self.assertNotIn('chat.delta', self.conversation._invalid_sources)
        self.assertIn('chat.alpha', self.conversation._invalid_sources)
        self.assertEqual(self.conversation.current_source(), 'chat.delta')
        targets = [row['target'] for row in self.runtime.store.rows('SELECT target FROM deliveries ORDER BY rowid')]
        self.assertEqual(targets, ['chat.alpha', 'chat.delta'])

    async def test_exhausted_fallbacks_clear_current_source_and_reply_location(self):
        self.declare_extra('charlie', fallback=True,
            availability=lambda: {'available': False, 'reason': '离线'})
        self.enable_fallback('chat.bravo')
        self.fail_sources.update({'chat.alpha', 'chat.bravo'})
        self.conversation.set_last_wake_source('chat.alpha')
        position = self.activate('run-exhaust', 'chat.alpha', 'root-a')
        invocation = Invocation('run-exhaust', 'main', metadata={'_reply_location': position})
        response_id = await self.conversation.respond('全部失败', invocation=invocation, response_id='exhausted')
        self.assertEqual(response_id, 'exhausted')
        self.assertEqual(self.received, [])
        self.assertEqual(self.conversation.current_source(), '')
        self.assertEqual(position, {'source_id': '', 'context': {}})
        self.assertEqual(self.runtime.current_run['_reply_location'], {'source_id': '', 'context': {}})
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertTrue({'chat.alpha', 'chat.bravo'} <= self.conversation._invalid_sources)
        self.assertNotIn('chat.charlie', self.conversation._invalid_sources)
        self.assertEqual(self.failed_deliveries, [
            ('chat.alpha', 'text', '全部失败', {'root_id': 'root-a'}),
            ('chat.bravo', 'text', '全部失败', {}),
        ])
        self.assertIsNotNone(self.runtime.store.one("SELECT id FROM events WHERE uid='response:exhausted'"))
        rows = self.runtime.store.rows('SELECT target,status FROM deliveries ORDER BY rowid')
        self.assertEqual([(row['target'], row['status']) for row in rows],
                         [('chat.alpha', 'failed'), ('chat.bravo', 'failed')])

    async def test_manual_source_switch_before_first_delivery_disables_fallback(self):
        self.enable_fallback('chat.alpha')
        self.fail_sources.add('chat.bravo')
        position = self.activate('run-manual', 'chat.alpha', 'root-a')
        invocation = Invocation('run-manual', 'main', metadata={'_reply_location': position})
        await Messaging(self.runtime).select_source(invocation, {'source_id': 'chat.bravo'})
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(position, {'source_id': 'chat.bravo', 'context': {}})
        await self.conversation.respond('手动目标失败', invocation=invocation, response_id='manual-fail')
        self.assertEqual(self.received, [])
        self.assertEqual(self.failed_deliveries,
                         [('chat.bravo', 'text', '手动目标失败', {})])
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(position, {'source_id': 'chat.bravo', 'context': {}})
        self.assertIn('chat.bravo', self.conversation._invalid_sources)
        self.assertNotIn('chat.alpha', self.conversation._invalid_sources)
        self.assertFalse(any(row['target'] == 'chat.alpha'
            for row in self.runtime.store.rows('SELECT target FROM deliveries')))

    async def test_temporary_receive_marks_event_and_forces_queue_insertion(self):
        self.settings.conversation.wake_insertion = 'next_boundary'
        self.runtime.emit = AsyncMock(return_value={'id': 1})
        await self.conversation.receive('chat', 'alpha', '临时任务', temporary=True)
        args, kwargs = self.runtime.emit.await_args
        self.assertEqual(args[:3], ('wake', 'chat', '临时任务'))
        self.assertTrue(kwargs['meta']['temporary_wake'])
        self.assertEqual(kwargs['insertion'], 'queue')
        await self.conversation.receive('chat', 'alpha', '普通任务')
        kwargs = self.runtime.emit.await_args.kwargs
        self.assertNotIn('temporary_wake', kwargs['meta'])
        self.assertEqual(kwargs['insertion'], 'next_boundary')
        with self.assertRaises(ValueError):
            await self.conversation.receive('chat', 'alpha', '错误参数', temporary=1)

    async def test_temporary_wake_failure_does_not_fallback_and_restores_source(self):
        from sakubot.wake_routing import activate, restore_temporary
        self.enable_fallback('chat.alpha')
        self.fail_sources.add('chat.bravo')
        self.conversation.select('chat.alpha')
        self.conversation.set_last_wake_source('chat.alpha')
        event = self.runtime.store.event('wake', 'chat', '临时失败', target='main',
            meta={'conversation_source': 'chat.bravo', 'temporary_wake': True})
        invocation = Invocation('temp-fail', 'main', metadata={'wake_events': [event]})
        self.runtime.current_run = {'id': 'temp-fail'}
        event = activate(self.runtime, event, invocation)
        await self.conversation.respond('临时回复', invocation=invocation, response_id='temp-reply')
        self.assertEqual(self.received, [])
        self.assertEqual(self.failed_deliveries,
                         [('chat.bravo', 'text', '临时回复', {})])
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertIn('chat.bravo', self.conversation._invalid_sources)
        self.assertNotIn('chat.alpha', self.conversation._invalid_sources)
        self.assertFalse(any(row['target'] == 'chat.alpha'
            for row in self.runtime.store.rows('SELECT target FROM deliveries')))
        self.assertTrue(restore_temporary(self.runtime, invocation))
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertEqual(invocation.metadata['_reply_location']['source_id'], 'chat.alpha')

    async def test_filtered_and_silent_outputs_do_not_consume_first_delivery(self):
        self.enable_fallback('chat.bravo')
        self.settings.conversation.ignore_parenthesized_messages = True
        self.settings.conversation.ignore_similar_messages = True
        self.fail_sources.add('chat.alpha')
        position = self.activate('run-filter', 'chat.alpha', 'root-a')
        invocation = Invocation('run-filter', 'main', metadata={'_reply_location': position})
        self.runtime.deliveries = Mock()
        with patch('sakubot.conversation.time.time', return_value=1000.0):
            scope = self.conversation.delivery_scope(self.conversation.output_route(invocation))
            self.conversation.remember_delivery(scope, {'text': '重复内容'})
            await self.conversation.respond('隐藏', invocation=invocation,
                                            send_to_source=False, response_id='silent')
            await self.conversation.respond('（忽略）', invocation=invocation, response_id='paren')
            await self.conversation.respond('重复内容', invocation=invocation, response_id='similar')
            target_invocation = Invocation('run-filter', 'main',
                                           metadata={'_reply_location': position, 'reply_target': 'chat:fixed'})
            await self.conversation.respond('固定', invocation=target_invocation, response_id='fixed')
            self.assertEqual(self.failed_deliveries, [])
            self.assertEqual(self.received, [])
            self.runtime.deliveries.enqueue_part.assert_called_once()
            await self.conversation.respond('真正投递', invocation=invocation, response_id='actual')
        self.assertEqual(self.received, [('chat.bravo', '真正投递', {})])
        self.assertEqual(self.failed_deliveries,
                         [('chat.alpha', 'text', '真正投递', {'root_id': 'root-a'})])
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')

    async def test_fallback_setting_override_defaults_and_catalog(self):
        def save_managed(**values):
            self.settings = self.settings.model_copy(update=values)
            self.runtime.config.settings = self.settings
        self.runtime.control = SimpleNamespace(configuration=SimpleNamespace(save_managed=save_managed))
        handlers = {'text': lambda packet: None}
        self.conversation.declare('chat', 'charlie', 'Charlie', handlers,
            availability=lambda: {'available': False, 'reason': '离线'}, fallback=True)
        self.assertFalse(self.conversation.is_fallback('chat.charlie'))
        with self.assertRaisesRegex(ValueError, '信任'):
            self.conversation.set_fallback('chat.charlie', True)
        self.conversation.set_trust('chat.charlie', True)
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        self.assertTrue(catalog['chat.charlie']['fallback'])
        self.assertFalse(catalog['chat.charlie']['available'])
        self.assertEqual(catalog['chat.charlie']['reason'], '离线')
        self.assertFalse(catalog['chat.alpha']['fallback'])
        self.conversation.set_fallback('chat.charlie', False)
        self.assertFalse(self.conversation.is_fallback('chat.charlie'))
        self.assertEqual(self.settings.conversation_source_fallback, {'chat.charlie': False})
        self.conversation.declare('chat', 'charlie', 'Charlie', handlers, fallback=True)
        self.assertFalse(self.conversation.is_fallback('chat.charlie'))
        self.conversation.set_fallback('chat.charlie', True)
        self.conversation.declare('chat', 'charlie', 'Charlie', handlers, fallback=False)
        self.assertTrue(self.conversation.is_fallback('chat.charlie'))
        self.conversation.declare('chat', 'delta', 'Delta', handlers)
        self.assertFalse(self.conversation.is_fallback('chat.delta'))
        self.conversation.set_trust('chat.delta', True)
        self.conversation.declare('chat', 'delta', 'Delta', handlers, fallback=True)
        self.assertTrue(self.conversation.is_fallback('chat.delta'))
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        self.assertTrue(catalog['chat.charlie']['fallback'])
        self.assertTrue(catalog['chat.delta']['fallback'])
        self.conversation.set_trust('chat.charlie', False)
        self.assertNotIn('chat.charlie', self.conversation.fallback_candidates(set()))
        with self.assertRaises(ValueError):
            self.conversation.set_fallback('chat.missing', True)
        with self.assertRaises(ValueError):
            self.conversation.set_fallback('chat.charlie', 'yes')
        with self.assertRaises(ValueError):
            self.conversation.declare('chat', 'bad', 'Bad', {}, fallback=1)

    async def test_invalid_source_is_skipped_then_cleared_by_successful_delivery(self):
        self.declare_extra('charlie', fallback=True)
        self.enable_fallback('chat.bravo')
        self.runtime.store.kv_set('conversation.source_last_used', {
            'chat.bravo': 300.0, 'chat.charlie': 200.0,
        })
        self.fail_sources.update({'chat.alpha', 'chat.bravo'})
        position = self.activate('run-one', 'chat.alpha', 'root-1')
        invocation = Invocation('run-one', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('第一轮', invocation=invocation, response_id='r1')
        self.assertEqual(self.received, [('chat.charlie', '第一轮', {})])
        self.assertTrue({'chat.alpha', 'chat.bravo'} <= self.conversation._invalid_sources)
        self.assertNotIn('chat.bravo', self.conversation.fallback_candidates(set()))
        self.fail_sources.remove('chat.bravo')
        position = self.activate('run-two', 'chat.bravo', 'root-2')
        invocation = Invocation('run-two', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('恢复', invocation=invocation, response_id='r2')
        self.assertEqual(self.received[-1], ('chat.bravo', '恢复', {'root_id': 'root-2'}))
        self.assertNotIn('chat.bravo', self.conversation._invalid_sources)
        self.assertIn('chat.bravo', self.conversation.fallback_candidates(set()))
        position = self.activate('run-three', 'chat.alpha', 'root-3')
        invocation = Invocation('run-three', 'main', metadata={'_reply_location': position})
        await self.conversation.respond('再次', invocation=invocation, response_id='r3')
        self.assertEqual(self.received[-1], ('chat.bravo', '再次', {}))

    async def test_mattermost_manual_sources_default_to_fallback_and_redeclare_on_mode_change(self):
        ChannelSources = fixture_plugin('mattermost', 'channels').ChannelSources
        conversation = self.conversation

        class Dummy(ChannelSources):
            def __init__(self):
                self.id = 'mattermost'
                self.config = {'channels': [
                    {'id': 'a' * 26, 'mode': 'manual'},
                    {'id': 'b' * 26, 'mode': 'main'},
                    {'id': 'c' * 26, 'mode': 'event'},
                ]}
                self.declared_channels = set()
                self.declared_channel_fallbacks = {}
                self.dynamic_channels = set()
            def conversation_source(self, identifier, name, *, handlers=None,
                                    availability=None, timeout=30, fallback=False):
                return conversation.declare(self.id, identifier, name, handlers or {},
                                            availability, timeout, fallback=fallback)
            def remove_conversation_source(self, identifier):
                conversation.remove(self.id, identifier)
            def deliver(self, packet, *, channel_id):
                pass
            def tool_event(self, packet, *, channel_id):
                pass
            def availability(self):
                return {'available': True, 'reason': ''}

        plugin = Dummy()
        plugin.sync_sources()
        source_a = plugin.source_id('a' * 26)
        source_b = plugin.source_id('b' * 26)
        source_c = plugin.source_id('c' * 26)
        self.settings.conversation_source_trust.update({'mattermost.' + source_a: True, 'mattermost.' + source_b: True})
        self.assertTrue(conversation.is_fallback('mattermost.' + source_a))
        self.assertFalse(conversation.is_fallback('mattermost.' + source_b))
        self.assertNotIn('mattermost.' + source_c, conversation.sources)

        self.settings.conversation_source_fallback = {'mattermost.' + source_a: False}
        plugin.config['channels'][0]['mode'] = 'main'
        plugin.config['channels'][1]['mode'] = 'manual'
        plugin.sync_sources()
        self.assertFalse(conversation.is_fallback('mattermost.' + source_a))
        self.assertTrue(conversation.is_fallback('mattermost.' + source_b))

        plugin.config['channels'][0]['mode'] = 'manual'
        plugin.config['channels'][1]['mode'] = 'main'
        plugin.sync_sources()
        self.assertFalse(conversation.is_fallback('mattermost.' + source_a))
        self.assertFalse(conversation.is_fallback('mattermost.' + source_b))
        catalog = {item['id']: item for item in conversation.catalog()['items']}
        self.assertFalse(catalog['mattermost.' + source_a]['fallback'])
        self.assertFalse(catalog['mattermost.' + source_b]['fallback'])

    async def test_qq_private_main_source_defaults_to_fallback(self):
        MainSources = fixture_plugin('qq', 'main_sources').MainSources
        conversation = self.conversation

        from sakubot.plugin import Plugin

        class Dummy(MainSources, Plugin):
            def __init__(self, runtime):
                self.id = 'qq'
                self.runtime = runtime
                self.settings = SimpleNamespace(
                    owner_id='123',
                    main_sessions=[
                        SimpleNamespace(type='private', number='123'),
                        SimpleNamespace(type='group', number='456'),
                    ])
                self.declared_main_targets = set()
            def conversation_source(self, identifier, name, *, handlers=None,
                                    availability=None, timeout=30, fallback=False):
                return conversation.declare(self.id, identifier, name, handlers or {},
                                            availability, timeout, fallback=fallback)
            def remove_conversation_source(self, identifier):
                conversation.remove(self.id, identifier)
            async def main_response(self, packet, *, target):
                return None
            async def main_tool_event(self, packet, *, target):
                return None
            def availability(self):
                return {'available': True, 'reason': ''}

        plugin = Dummy(self.runtime)
        plugin.sync_main_sources()
        self.settings.conversation_source_trust.update({'qq.private_123': True, 'qq.group_456': True})
        self.assertTrue(conversation.is_fallback('qq.private_123'))
        self.assertFalse(conversation.is_fallback('qq.group_456'))
        self.settings.conversation_source_fallback = {'qq.group_456': True}
        self.assertTrue(conversation.is_fallback('qq.group_456'))

    async def test_fallback_api_updates_catalog_and_persists_managed_setting(self):
        self.settings.conversation_source_trust['chat.bravo'] = True
        import httpx
        from fastapi import FastAPI
        from sakubot.chat import register_chat_api

        def save_managed(**values):
            self.settings = self.settings.model_copy(update=values)
            self.runtime.config.settings = self.settings

        self.runtime.control = SimpleNamespace(
            lock=asyncio.Lock(),
            configuration=SimpleNamespace(save_managed=save_managed),
        )
        app = FastAPI()
        register_chat_api(app, lambda: None, self.runtime, self.runtime.config)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://app.invalid') as client:
            response = await client.put('/api/conversation-sources/fallback',
                json={'source_id': 'chat.bravo', 'fallback': True})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        catalog = {item['id']: item for item in data['items']}
        self.assertTrue(catalog['chat.bravo']['fallback'])
        self.assertFalse(catalog['chat.alpha']['fallback'])
        self.assertEqual(self.settings.conversation_source_fallback, {'chat.bravo': True})
