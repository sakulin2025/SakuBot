import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from sakubot.context_rows import context_row, describe, transient_row
from sakubot.injections import injection
from sakubot.main_context import complete, load, recorded_messages, turn_messages
from sakubot.prompt_policy import header_message, trace_context, wake_context
from sakubot.runtime import Runtime
from sakubot.store import Store, encode
from sakubot.wake_messages import event_rows


class ContextWeavingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name))
        self.addCleanup(self.store.db.close)
        self.runtime = NS(
            store=self.store, current_run=None, chat=NS(event=Mock()),
            config=NS(settings=NS(conversation=NS(source_change_enabled=True))),
        )

    def event(self, mode='context'):
        return self.store.event('wake', 'example', 'User request', target='main', meta={
            'source_change_notice': {'text': 'Source changed', 'mode': mode},
            'history_context': [{'role': 'user', 'content': 'Earlier reference'}],
            'injected_context': [
                {'role': 'assistant', 'content': 'Saved reference'},
                {'role': 'user', 'content': 'Temporary reference', '_temporary': True},
            ],
            'temporary_context': 'Task requirement',
            'source_risk_warning': 'Source risk warning',
        })

    def test_live_and_backfill_share_persistence_rules(self):
        event = self.event()
        live = event_rows(event, source_change_enabled=True)
        self.assertEqual(turn_messages(live), recorded_messages(event))
        self.assertEqual([describe(row)['kind'] for row in live], [
            'source_change', 'wake_context', 'wake_context', 'wake_context', 'temporary', 'temporary', 'wake',
        ])
        self.assertEqual([row['content'] for row in turn_messages(live)[:-1]], [
            '【主会话源变更提醒】\nSource changed', 'Earlier reference', 'Saved reference',
        ])
        self.assertTrue(turn_messages(live)[-1]['content'].startswith('User request\n'))
        temporary = self.event(mode='temporary')
        live = event_rows(temporary, source_change_enabled=True)
        self.assertEqual(turn_messages(live), recorded_messages(temporary))
        self.assertNotIn('Source changed', ' '.join(row['content'] for row in turn_messages(live)))

    def test_turn_excludes_history_and_keeps_absorbed_event_provenance(self):
        first = self.event()
        later = self.store.event('wake', 'example', 'Followup', target='main')
        historical = self.store.event('context', 'example', 'Previous')
        prior, = load(self.runtime)[1]
        self.assertEqual(prior['_event_id'], historical['id'])
        inv = NS(run_id='run', metadata={'absorbed_events': [later['id']]})
        self.store.execute("INSERT INTO runs (id,event_id,status) VALUES ('run',?,'running')", (first['id'],))
        self.store.execute("UPDATE events SET status='running' WHERE id IN (?,?)", (first['id'], later['id']))
        self.store.execute("UPDATE events SET meta=? WHERE id=?", (encode({'absorbed_run_id': 'run'}), later['id']))
        messages = [
            header_message('Fixed header'), prior,
            context_row({'role': 'user', 'content': 'Pending'}, 'pending'),
            *event_rows(first, source_change_enabled=True),
            context_row({'role': 'assistant', 'tool_calls': [{'id': 'call'}]}, 'assistant'),
            context_row({'role': 'tool', 'content': 'Result', 'tool_call_id': 'call'}, 'tool'),
            *event_rows(later, source_change_enabled=True),
            context_row({'role': 'assistant', 'content': 'Answer'}, 'assistant'),
        ]
        complete(self.runtime, first, inv, messages, 'Answer')
        _, history = load(self.runtime)
        self.assertEqual(len([row for row in history if row['_event_id'] == historical['id']]), 1)
        self.assertEqual([row['role'] for row in history[-4:]], ['assistant', 'tool', 'user', 'assistant'])
        self.assertEqual(history[-2]['_event_id'], later['id'])
        self.assertEqual(history[-2]['_history_position'], history[-1]['_history_position'])
        self.assertEqual(history[1]['content'], 'Pending')
        self.assertEqual(len(self.store.rows('SELECT event_id FROM main_context_turns')), 2)

    def test_first_request_summary_aggregates_only_that_step(self):
        inv = NS(metadata={
            'temporary_contexts': [{'step': 1, 'messages': [1, 2]}, {'step': 1, 'messages': [3]},
                                   {'step': 2, 'messages': [4, 5, 6, 7]}],
            'function_snapshots': [{'step': 1, 'functions': [1, 2]}],
        })
        self.assertEqual(Runtime.first_request_summary(None, inv), {'injection_count': 3, 'tool_count': 2})

    def test_trace_distinguishes_turn_context_and_one_shot(self):
        event = self.event(mode='temporary')
        inv = NS(metadata={}, temporary_context=[injection('Opening', source='plugin', role='user')])
        messages = [header_message('Fixed'), *event_rows(event, source_change_enabled=True)]
        wake_context(messages, inv, [])
        self.assertEqual([row['content'] for row in messages[:2]], ['Fixed', 'Opening'])
        one_shot = transient_row(injection('Next request only', source='plugin'), scope='request')
        trace_context(inv, [*messages, one_shot], 1)
        trace_context(inv, messages, 2)
        traces = inv.metadata['temporary_contexts']
        self.assertEqual([trace['step'] for trace in traces], [1])
        self.assertEqual(traces[0]['messages'][-1]['_context']['scope'], 'request')
        self.assertEqual([row['content'] for row in turn_messages(messages)[:-1]], [
            'Earlier reference', 'Saved reference',
        ])
        self.assertEqual(json.loads(event['meta'])['source_change_notice']['text'], 'Source changed')
