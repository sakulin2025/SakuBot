import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

from pydantic import ValidationError

from sakubot.compression import Compression
from sakubot.config import Settings
from sakubot.context_archive import working_summary
from sakubot.context_maintenance import begin
from sakubot.context_rows import context_row
from sakubot.main_context import load
from sakubot.store import Store, encode


class ContextCompressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = Store(Path(folder.name))
        self.addCleanup(store.db.close)
        self.settings = Settings(
            enabled=True, compression_mode='truncate', main_model_id='model',
            providers=[{'id': 'provider', 'name': 'Test', 'api_base': 'https://example.test'}],
            models=[{'id': 'model', 'provider_id': 'provider', 'model_id': 'test',
                     'context_window': 4000, 'extra_body': {'max_tokens': 256}}],
        )
        self.runtime = NS(store=store, config=NS(settings=self.settings), current_run=None, jobs=[],
                          conversation=NS(process=Mock(), notify=AsyncMock()), live=NS(publish=Mock()),
                          metrics=NS(compacted=Mock()), model=NS(complete_task=AsyncMock()))
        self.compression = self.runtime.compression = Compression(self.runtime)
        self.runtime.personas = Mock()
        self.runtime.personas.get.return_value = {'compression_notice': '整理中'}
        self.inv = NS(agent_id='main', persona_id='custom', model_id='model', run_id='run', metadata={}, instance=None)
        self.header = {'role': 'system', 'content': 'Fixed instructions'}

    def save_turn(self, rows, position):
        store = self.runtime.store
        event = store.event('context', 'test', f'Turn {position}', target='main')
        store.execute('INSERT INTO main_context_turns VALUES (?,\'\',\'\',?,?)',
                      (event['id'], encode({'active': rows}), position))

    def test_mode_defaults_to_summary_and_rejects_unknown_values(self):
        self.assertEqual(Settings().compression_mode, 'llm_summary')
        with self.assertRaises(ValidationError):
            Settings(compression_mode='unknown')

    async def test_threshold_cuts_the_oldest_complete_turn_and_persists_position(self):
        self.save_turn([{'role': 'user', 'content': 'a' * 3900},
                        {'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
                        {'role': 'tool', 'content': 'result', 'tool_call_id': 'call'}], 1)
        self.save_turn([{'role': 'user', 'content': 'b' * 3900}], 2)
        self.save_turn([{'role': 'user', 'content': 'c' * 3900}], 3)
        store = self.runtime.store
        store.kv_set('agent:main-summary', {'cutoff': 0, 'text': 'Previous summary'})
        _, history = load(self.runtime)
        temporary = context_row({'role': 'user', 'content': 'Temporary instructions'}, 'temporary', persist=False)
        active = context_row({'role': 'user', 'content': 'Current task'}, 'wake')
        messages = [self.header, working_summary('Previous summary'), *history, temporary, active]
        self.compression.cooldown['main'] = time.time() + 120

        result = await self.compression.compact(messages, self.inv, [])

        self.runtime.personas.get.assert_called_once_with('custom')
        self.assertEqual(self.runtime.conversation.notify.await_args.args, ('整理中',))
        self.assertEqual(result['status'], 'done')
        self.assertEqual(messages, [self.header, *history[3:], temporary, active])
        memo, reloaded = load(self.runtime)
        self.assertEqual(memo, {'cutoff': 0, 'position': 1, 'text': '', 'archives': []})
        self.assertEqual(reloaded, history[3:])
        self.assertEqual(len(store.rows('SELECT id FROM events')), 3)
        self.assertEqual(len(store.rows('SELECT position FROM main_context_turns')), 3)
        self.assertEqual(store.rows('SELECT id FROM context_archives'), [])
        self.assertEqual(self.inv.metadata['compressions'][0]['mode'], 'truncate')
        self.runtime.model.complete_task.assert_not_awaited()

    async def test_below_threshold_does_not_schedule_prewarm(self):
        rows = [{'role': 'user', 'content': 'a' * 8000, '_history_position': 1}]
        self.assertIsNone(await self.compression.compact([self.header, *rows], self.inv, []))
        self.assertEqual(self.runtime.jobs, [])
        self.runtime.model.complete_task.assert_not_awaited()

    async def test_idle_and_manual_use_the_selected_mode(self):
        instance = NS(id='main', busy=False, resetting=False, lock=asyncio.Lock())
        runtime = self.runtime
        runtime.agents = NS(get=lambda _: instance)
        runtime.chat = NS(boundary=lambda: {'cutoff': 0, 'revision': 1})
        runtime.control = NS(quiescing=lambda: False)
        runtime.main_activity = NS(has_pending=lambda: False, changed=asyncio.Event(),
                                   snapshot=lambda: {'active_run_id': None, 'revision': 1})
        runtime.idle_compression = NS(completed=Mock())
        runtime.changed = asyncio.Event()
        runtime.registry = NS(model_tools=lambda _: [])
        runtime.main_history = lambda: load(runtime)

        def prepare(inv):
            inv.model_id = 'model'
            inv.metadata.update(_model_settings=self.settings, _prompt_header='Fixed instructions')

        runtime.prepare_agent = prepare
        instance.dispatch = AsyncMock()
        for position in range(1, 4):
            self.save_turn([{'role': 'user', 'content': 'x' * 2850}], position)

        for trigger, expected in [('idle', 2), ('manual', 3)]:
            if trigger == 'manual':
                self.save_turn([{'role': 'user', 'content': 'New turn'}], 4)
                self.settings.compression_enabled = False
            result = begin(runtime, trigger=trigger)
            await self.compression.manual_job
            run = runtime.store.one('SELECT status FROM runs WHERE id=?', (result['run_id'],))
            self.assertEqual(run['status'], 'done')
            memo, history = runtime.main_history()
            self.assertEqual(memo['position'], expected)
            self.assertEqual(len(history), 1)
        runtime.model.complete_task.assert_not_awaited()
        runtime.conversation.notify.assert_not_awaited()

    async def test_untagged_history_keeps_latest_user_and_tool_batch_together(self):
        latest = [{'role': 'user', 'content': 'Latest question'},
                  {'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
                  {'role': 'tool', 'content': 'result', 'tool_call_id': 'call'},
                  {'role': 'assistant', 'content': 'Answer'}]
        self.inv.agent_id = 'auxiliary'
        messages = [self.header, {'role': 'user', 'content': 'Old question'},
                    {'role': 'assistant', 'content': 'Old answer'}, *latest]
        await self.compression.compact(messages, self.inv, [], force=True)
        self.assertEqual(messages, [self.header, *latest])

    async def test_summary_mode_still_archives_and_inserts_working_summary(self):
        self.settings.compression_mode = 'llm_summary'
        self.runtime.model.complete_task.side_effect = [({'content': 'Archive'}, {}), ({'content': 'Summary'}, {})]
        self.save_turn([{'role': 'user', 'content': 'Old details ' * 100}], 1)
        self.save_turn([{'role': 'user', 'content': 'Latest question'}], 2)
        _, history = load(self.runtime)
        messages = [self.header, *history]

        await self.compression.compact(messages, self.inv, [], force=True)

        self.assertEqual(messages, [self.header, working_summary('Summary'), history[1]])
        self.assertEqual(self.runtime.model.complete_task.await_count, 2)
        self.assertEqual(len(self.runtime.store.rows('SELECT id FROM context_archives')), 1)

    async def test_disabled_only_truncates_at_window_and_keeps_tool_batches(self):
        self.settings.compression_enabled = False
        self.settings.compression_mode = 'llm_summary'
        self.save_turn([{'role': 'user', 'content': 'a' * 3300},
                        {'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
                        {'role': 'tool', 'content': 'result', 'tool_call_id': 'call'}], 1)
        for pos in (2, 3):
            self.save_turn([{'role': 'user', 'content': 'b' * 3900}], pos)
        _, history = load(self.runtime)
        active = context_row({'role': 'user', 'content': 'Current task'}, 'wake')
        messages = [self.header, *history, active]
        original = list(messages)
        await self.compression.compact(messages, self.inv, [])
        self.assertEqual(messages, original)
        self.assertFalse(self.runtime.jobs)
        tools = [{'name': 'demo', 'description': 'd' * 1000}]
        tail = [{'role': 'user', 'content': 't' * 1400}]
        await self.compression.compact(messages, self.inv, tools, request_tail=tail)
        self.assertEqual(messages, [self.header, *history[3:], active])
        self.assertEqual(load(self.runtime)[1], history[3:])
        self.assertEqual(self.inv.metadata['compressions'][0]['trigger'], 'overflow')
        self.runtime.model.complete_task.assert_not_awaited()
        self.runtime.conversation.notify.assert_not_awaited()
        self.runtime.conversation.process.assert_not_called()

    async def test_oversized_current_request_does_not_commit_history_loss(self):
        self.settings.compression_enabled = False
        self.save_turn([{'role': 'user', 'content': 'Old'}], 1)
        _, history = load(self.runtime)
        active = context_row({'role': 'user', 'content': 'x' * 16000}, 'wake')
        messages = [self.header, *history, active]
        with self.assertRaisesRegex(RuntimeError, '超过模型窗口'):
            await self.compression.compact(messages, self.inv, [])
        self.assertEqual(messages, [self.header, *history, active])
        self.assertEqual(load(self.runtime)[1], history)

    async def test_final_overflow_guard_during_summary_cooldown(self):
        self.settings.compression_mode = 'llm_summary'
        self.compression.cooldown['main'] = time.time() + 120
        active = context_row({'role': 'user', 'content': 'Current task'}, 'wake')
        messages = [self.header, working_summary('x' * 16000), active]
        await self.compression.compact(messages, self.inv, [])
        await self.compression.compact(messages, self.inv, [], trigger='overflow')
        self.assertEqual(messages, [self.header, active])
        self.runtime.model.complete_task.assert_not_awaited()
