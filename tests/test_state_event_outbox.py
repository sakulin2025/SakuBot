import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot.automation.events import TRIGGER_MAX_BYTES
from sakubot.states import States
from sakubot.store import Store, encode


class StateOutboxTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(Path(root))
        self.addCleanup(self.store.db.close)
        self.runtime = SimpleNamespace(store=self.store, scripts=SimpleNamespace(stopping=False))
        self.deliveries = []

    async def deliver(self, name, payload, *, uid, retry_on_full):
        self.assertTrue(retry_on_full)
        self.assertLessEqual(len(encode(payload).encode()), TRIGGER_MAX_BYTES)
        self.deliveries.append((name, payload, uid))
        return []

    def outbox(self):
        return self.store.rows('SELECT * FROM system_state_outbox ORDER BY rowid')

    async def test_startup_baseline_preserves_existing_outbox_without_emitting_boot_changes(self):
        original = States(self.runtime)
        original.pause_events()
        identifier = original.declare('demo', 'period', 'Period')
        original.establish_baseline()
        original.update(identifier, 'evening', by='demo')
        original.pause_events()
        original.remove_owner('demo')
        queued = self.outbox()

        running = States(self.runtime)
        running.pause_events()
        running.declare('demo', 'period', 'Period')
        running.update(identifier, 'morning', by='demo')
        plugin = SimpleNamespace(emit_trigger=self.deliver)
        await running.flush_outbox(plugin)
        self.assertEqual(self.deliveries, [])
        running.establish_baseline()
        self.assertEqual(running.read(identifier)['value'], 'morning')
        self.assertEqual(self.outbox(), queued)
        await running.flush_outbox(plugin)
        self.assertEqual([payload['value'] for _, payload, _ in self.deliveries], ['evening'])
        running.update(identifier, 'afternoon', by='demo')
        await running.flush_outbox(plugin)
        self.assertEqual([payload['value'] for _, payload, _ in self.deliveries], ['evening', 'afternoon'])

    async def test_oversized_payload_delivers_summary_and_preserves_exact_values(self):
        states = States(self.runtime)
        states.pause_events()
        key = states.declare('demo', 'large', 'Large JSON', type='json')
        normal = states.declare('demo', 'small', 'Small state')
        states.establish_baseline()
        initial = {'text': 'x' * (TRIGGER_MAX_BYTES // 2)}
        changed = {'text': '字' * (TRIGGER_MAX_BYTES // 3)}
        states.update(key, initial, by='demo')
        states.update(key, changed, by='demo')
        states.update(normal, 'ok', by='demo')

        await states.flush_outbox(SimpleNamespace(emit_trigger=self.deliver))
        self.assertEqual(states.read(key)['value'], changed)
        self.assertEqual([name for name, _, _ in self.deliveries],
                         ['changed.demo.large', 'changed.demo.large', 'changed.demo.small'])
        compact = self.deliveries[1][1]
        self.assertTrue(compact['values_omitted'])
        self.assertNotIn('value', compact)
        history = self.store.one('SELECT old_value,value FROM system_state_history WHERE seq=?',
                                 (compact['history_seq'],))
        self.assertEqual(json.loads(history['old_value']), initial)
        self.assertEqual(json.loads(history['value']), changed)
        self.assertEqual(self.outbox(), [])

    async def test_transient_failure_retries_same_uid_in_order_without_starving_another_state(self):
        states = States(self.runtime)
        states.pause_events()
        first = states.declare('demo', 'first', 'First')
        other = states.declare('demo', 'other', 'Other')
        states.establish_baseline()
        states.update(first, 'one', by='demo')
        states.update(first, 'two', by='demo')
        states.update(other, 'ok', by='demo')
        original = self.outbox()
        attempted = []

        async def intermittently_unavailable(name, payload, *, uid, retry_on_full):
            attempted.append(uid)
            if uid == original[0]['uid'] and attempted.count(uid) == 1:
                raise RuntimeError('temporary delivery failure')
            return await self.deliver(name, payload, uid=uid, retry_on_full=retry_on_full)

        plugin = SimpleNamespace(emit_trigger=intermittently_unavailable)
        with patch('sakubot.states.time.time', return_value=100):
            await states.flush_outbox(plugin)
            await states.flush_outbox(plugin)
        self.assertEqual(attempted, [original[0]['uid'], original[2]['uid']])
        self.assertEqual(self.outbox()[0]['retry_at'], 102)
        self.assertEqual(self.outbox()[0]['attempts'], 1)
        with patch('sakubot.states.time.time', return_value=103):
            await states.flush_outbox(plugin)
        self.assertEqual([payload['value'] for _, payload, _ in self.deliveries], ['ok', 'one', 'two'])
        self.assertEqual(attempted[-2:], [original[0]['uid'], original[1]['uid']])
        self.assertEqual(self.outbox(), [])

    async def test_legacy_corrupt_entry_is_preserved_and_other_updates_deliver(self):
        self.store.execute('CREATE TABLE system_state_outbox(uid TEXT PRIMARY KEY,id TEXT NOT NULL,data TEXT NOT NULL)')
        self.store.execute('INSERT INTO system_state_outbox VALUES (?,?,?)',
                           ('malformed', 'demo.first', 'invalid JSON'))
        states = States(self.runtime)
        states.pause_events()
        first = states.declare('demo', 'first', 'First')
        states.establish_baseline()
        states.update(first, 'ok', by='demo')

        plugin = SimpleNamespace(emit_trigger=self.deliver)
        await states.flush_outbox(plugin)
        await states.flush_outbox(plugin)
        self.assertEqual([payload['value'] for _, payload, _ in self.deliveries], ['ok'])
        pending, = self.outbox()
        self.assertEqual(pending['uid'], 'malformed')
        self.assertEqual(pending['attempts'], 1)
        self.assertIsNone(pending['retry_at'])
        log = self.store.one("SELECT data FROM logs WHERE event='state.outbox.failed'")
        self.assertEqual(json.loads(log['data'])['uid'], 'malformed')
