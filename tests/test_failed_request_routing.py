import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

from sakubot.conversation import Conversation
from sakubot.failed_requests import FailedRequests
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.source_trust import may_manage
from sakubot.store import Store, encode
from sakubot.tool_access import ToolAccess
from sakubot.wake_routing import absorbable_wakes


class FailedRequestRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        self.addCleanup(self.store.db.close)
        settings = NS(ready=lambda: True, unlimited_steps=False, conversation_source_trust={}, conversation=NS(source_change_enabled=True,
                      wake_insertion='same_source_boundary', same_source_priority=False))
        self.runtime = NS(store=self.store, conversation=None, current_run=None,
                          config=NS(settings=settings), live=Mock(), chat=Mock(),
                          changed=asyncio.Event(), registry=NS(), error='')
        self.runtime.tool_access = ToolAccess(self.runtime)
        self.runtime.main_activity = Mock()
        self.runtime.persona_chat_fields = Mock(return_value={})
        self.runtime.workspaces = NS(message_info=lambda inv: {})
        self.runtime.conversation = Conversation(self.runtime)
        self.runtime.failed_requests = FailedRequests(self.runtime)
        for identifier in ('alpha', 'bravo', 'charlie'):
            self.runtime.conversation.declare('chat', identifier, identifier, {})
        self.runtime.conversation.select('chat.charlie')
        self.first = self.store.event('wake', 'chat', 'First', target='main', status='failed',
            meta={'conversation_source': 'chat.alpha', 'insertion_mode': 'next_boundary',
                  'source_trusted_at_receive': True, 'wake_submitted': True})
        self.second = self.store.event('wake', 'chat', 'Absorbed', target='main', status='failed',
            meta={'conversation_source': 'chat.bravo', 'source_trusted_at_receive': True})
        self.messages = [
            {'role': 'system', 'content': 'Old prompt'},
            {'role': 'user', 'content': 'First'},
            {'role': 'assistant', 'tool_calls': [{'id': 'call', 'type': 'function',
                                                 'function': {'name': 'worked', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'call', 'content': 'Original result'},
            {'role': 'user', 'content': 'Absorbed'},
        ]
        self.checkpoint = {
            'failed': True, 'send_result_to_source': True,
            'routing': {'source_id': 'chat.bravo', 'reply_context': {'root_id': 'root-b'},
                        'wake_source': 'conversation:chat.bravo'},
            'metadata': {'wake_events': [self.first, self.second],
                         'absorbed_events': [self.second['id']],
                         'sent_source_texts': {'chat.bravo': ['Already sent']}},
        }

    def queue_retry(self, packed=False):
        self.store.execute(
            "INSERT INTO runs (id,event_id,started,status,trace,error) VALUES (?,?,1,'failed',?,'Model failure')",
            ('old', self.first['id'], encode({'messages': self.messages, 'retry_checkpoint': self.checkpoint})))
        if packed:
            self.store.save_trace("old", {"messages": self.messages, "retry_checkpoint": self.checkpoint})
        self.runtime.failed_requests.queue(self.first['id'])
        return self.store.one('SELECT * FROM events WHERE id=?', (self.first['id'],))

    def test_retry_restores_final_request_without_new_tool_budget(self):
        self.checkpoint['metadata']['_remaining_tool_rounds'] = 0
        self.checkpoint['one_shot'] = [{'role': 'system', 'content': '只回复文字',
            '_injection': {'source': 'framework.tool_round_limit', 'lifetime': 'request'}}]
        queued = self.queue_retry(packed=True)
        self.runtime.current_run = {'id': 'new'}
        inv = Invocation('new', 'main', metadata={'_prompt_header': 'Current prompt'})
        messages = self.runtime.failed_requests.restore(queued, inv)
        self.assertEqual(inv.metadata['_remaining_tool_rounds'], 0)
        self.assertEqual(inv.temporary_next, self.checkpoint['one_shot'])
        self.assertEqual(Runtime.absorb_wakes(self.runtime, messages, inv), 0)

    def test_queued_retry_stays_out_of_normal_wake_absorption(self):
        queued = self.queue_retry()
        data = json.loads(queued['meta'])
        self.assertNotIn('insertion_mode', data)
        self.assertEqual(data['retry_from_run'], 'old')
        self.runtime.current_run = {'id': 'another', 'wake_source': 'conversation:chat.alpha'}
        invocation = NS(metadata={}, run_id='another')
        self.assertEqual(absorbable_wakes(self.runtime, invocation), [])

    async def test_worker_restores_before_callbacks_without_consuming_new_pending(self):
        self.queue_retry()
        self.runtime.control = NS(quiescing=lambda: False)
        self.runtime.agents = NS(instances={}, get=lambda name: NS(dispatch=AsyncMock()))
        self.runtime.prepare_agent = lambda inv: inv.metadata.update(_prompt_header='Current prompt')
        self.runtime.prompt = Mock(side_effect=AssertionError('Retry consumed newly pending context'))
        self.runtime.collect_wake_context = AsyncMock()
        self.runtime.conversation.process = Mock()
        inspected = asyncio.Event()
        seen = {}

        async def run_model(messages, inv):
            seen.update(messages=messages, invocation=inv, route=dict(self.runtime.current_run),
                        source=self.runtime.conversation.current_source())
            inspected.set()
            # No model traffic, delivery, or tool execution is needed.
            raise asyncio.CancelledError()

        self.runtime.agent_loop = run_model
        worker = asyncio.create_task(Runtime.worker(self.runtime))
        try:
            await asyncio.wait_for(inspected.wait(), 2)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self.runtime.prompt.assert_not_called()
        self.runtime.collect_wake_context.assert_not_called()
        self.assertEqual(seen['source'], 'chat.bravo')
        self.assertEqual(seen['route']['wake_source'], 'conversation:chat.bravo')
        self.assertEqual(seen['route']['_reply_location']['context'], {'root_id': 'root-b'})
        self.assertEqual(seen['messages'][-2]['content'], 'Original result')
        self.assertEqual(seen['invocation'].metadata['sent_source_texts'], {'chat.bravo': ['Already sent']})
        self.assertFalse(may_manage(self.runtime, seen['invocation']))
        self.assertTrue(any(row['_injection']['source'] == 'framework.retry.source_trust'
                            for row in seen['invocation'].temporary_context))

    def test_legacy_trace_with_no_destination_is_retried_on_web(self):
        self.checkpoint.pop('routing')
        queued = self.queue_retry()
        inv = Invocation('new', 'main', metadata={'_prompt_header': 'Current prompt'})
        self.runtime.current_run = {'id': inv.run_id}
        self.runtime.failed_requests.restore(queued, inv)
        self.assertFalse(inv.send_result_to_source)
        self.assertFalse(self.runtime.current_run['send_result_to_source'])
        self.assertEqual(inv.metadata['_reply_location']['source_id'], '')
        self.assertEqual(self.runtime.conversation.current_source(), 'chat.charlie')

    def test_checkpoint_keeps_its_thread_snapshot_when_current_thread_changes(self):
        inv = Invocation('new', 'main')
        position = {'source_id': 'chat.bravo', 'context': {'root_id': 'root-b'}}
        inv.metadata['_reply_location'] = position
        self.runtime.current_run = {'id': inv.run_id, 'wake_source': 'conversation:chat.bravo'}
        result = self.runtime.failed_requests.routing_checkpoint(inv)
        position['context']['root_id'] = 'later-thread'
        self.assertEqual(result, self.checkpoint['routing'])

    async def test_local_failure_keeps_absorbed_input_without_stalling_queued_work(self):
        self.store.execute("UPDATE events SET status='pending',priority=100,meta=? WHERE id=?",
                           (encode({'insertion_mode': 'next_boundary'}), self.first['id']))
        self.store.execute("UPDATE events SET status='pending' WHERE id=?", (self.second['id'],))
        unrelated = self.store.event('wake', 'background', 'Already queued', target='main', priority=80)
        self.runtime.control = NS(quiescing=lambda: False)
        self.runtime.agents = NS(instances={}, get=lambda name: NS(dispatch=AsyncMock()))
        self.runtime.prepare_agent = Mock()
        self.runtime.prompt = Mock(return_value=[])
        self.runtime.collect_wake_context = AsyncMock()
        self.runtime.conversation.process = Mock()
        entered = asyncio.Event()
        seen = []

        async def run_model(messages, inv):
            identifier = inv.metadata['_main_event_id']
            seen.append(identifier)
            if identifier == self.first['id']:
                self.store.execute("UPDATE events SET status='running',meta=json_set(meta,'$.absorbed_run_id',?) WHERE id=?",
                                   (inv.run_id, self.second['id']))
                inv.metadata['absorbed_events'] = [self.second['id']]
                raise RuntimeError('Local preflight failed')
            entered.set()
            raise asyncio.CancelledError()

        self.runtime.agent_loop = run_model
        worker = asyncio.create_task(Runtime.worker(self.runtime))
        try:
            await asyncio.wait_for(entered.wait(), 2)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self.assertEqual(seen, [self.first['id'], unrelated['id']])
        self.assertEqual(self.store.one('SELECT status FROM events WHERE id=?', (self.first['id'],))['status'], 'failed')
        self.assertEqual(self.store.one('SELECT status FROM events WHERE id=?', (self.second['id'],))['status'], 'pending')

    async def test_model_preflight_failure_cannot_be_manually_replayed(self):
        progress = NS(enabled=False, mode='remind', tool_threshold=5, seconds_threshold=30)
        progress.model_copy = lambda **kwargs: progress
        settings = self.runtime.config.settings
        settings.max_steps = 1
        settings.progress_reminder = progress
        self.runtime.prepare_agent = Mock()
        self.runtime.prepare_wake_batch = AsyncMock()
        self.runtime.prompt_environment = lambda _: []
        self.runtime.compression = NS(compact=AsyncMock())
        self.runtime.save_trace = Mock()
        self.runtime.model = NS(complete=AsyncMock(side_effect=RuntimeError('context window too small')))
        self.runtime.conversation.process = Mock()
        self.runtime.current_run = {'id': 'new'}
        inv = Invocation('new', 'main', metadata={
            '_prompt_header': 'Current prompt', '_model_settings': NS(selected_model=lambda **kwargs: (None, None))})
        with self.assertRaisesRegex(RuntimeError, 'context window too small'):
            await Runtime.agent_loop(self.runtime, self.messages.copy(), inv)
        self.assertFalse(inv.metadata['retry_checkpoint']['failed'])
