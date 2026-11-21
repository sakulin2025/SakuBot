import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from sakubot.automation.events import TriggerQueueFull
from sakubot.automation.service import Scripts
from sakubot.store import Store, encode


class AutomationDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        store = Store(Path(root))
        self.addCleanup(store.db.close)
        self.runtime = SimpleNamespace(
            config=SimpleNamespace(root=Path(root)),
            store=store,
            live=SimpleNamespace(publish=Mock()),
            registry=SimpleNamespace(
                loaded=lambda plugin_id: True,
                availability=lambda plugin_id: {'available': True},
            ),
        )
        self.service = Scripts(self.runtime)
        self.save_script('merge')

    def save_script(self, concurrency):
        script = {
            'id': 'example', 'name': 'Example', 'enabled': True,
            'parameters': {'type': 'object'}, 'concurrency': concurrency,
            'version': 'a' * 32, 'api_version': 2,
        }
        self.runtime.store.execute(
            'INSERT OR REPLACE INTO automation_scripts VALUES (?,?)', (script['id'], encode(script)))

    def binding(self, identifier, *, source='demo.changed.*', params=None, script_params=None, wake=False):
        binding = {
            'id': identifier, 'name': identifier, 'target_kind': 'wake' if wake else 'script',
            'enabled': True, 'source': source, 'source_params': params or {},
            'params': script_params or {}, 'script_id': 'example', 'prompt': 'Observe this event',
        }
        self.runtime.store.execute('INSERT INTO automation_bindings VALUES (?,?)', (identifier, encode(binding)))

    def listeners(self, *listeners):
        records = {}
        for identifier, overrides in listeners:
            records[identifier] = {
                'id': identifier, 'generation': 'v1', 'source': 'demo.changed.*',
                'source_params': {}, 'enabled': True, 'once': False,
                'expires_at': time.time() + 60, 'prompt': 'Observe this event',
                'name': identifier, 'block_scripts': False, **overrides,
            }
        self.runtime.store.kv_set('automation:listeners', records)

    async def emit(self, uid, value=5):
        return await self.service.sources.emit('demo', 'changed.entity', {'value': value}, uid=uid)

    async def test_merge_keeps_each_binding_and_manual_run_independent(self):
        manual_run = self.service.enqueue('example', params={'label': 'manual'})
        self.binding('first', script_params={'label': 'first'})
        self.binding('second', script_params={'label': 'second'})

        first, second = await self.emit('event-1')
        self.assertEqual({first['status'], second['status']}, {'queued'})
        self.assertEqual(len({manual_run['id'], first['id'], second['id']}), 3)

        updated = await self.emit('event-2', value=7)
        self.assertEqual([run['id'] for run in updated], [first['id'], second['id']])
        self.assertTrue(all(run['status'] == 'merged' for run in updated))
        for uid in ('event-1', 'event-2'):
            duplicates = await self.emit(uid)
            self.assertEqual([run['id'] for run in duplicates], [first['id'], second['id']])
            self.assertTrue(all(run['duplicate'] for run in duplicates))
        for run, label in ((first, 'first'), (second, 'second')):
            payload = self.service.detail(run['id'])['input']
            self.assertEqual(payload['params'], {'label': label})
            self.assertEqual(payload['event']['data'], {'value': 7})
        self.assertEqual(self.service.detail(manual_run['id'])['input']['params'], {'label': 'manual'})

    async def test_skip_only_blocks_another_run_of_the_same_binding(self):
        self.save_script('skip')
        self.service.enqueue('example')
        self.binding('first')
        self.binding('second')

        first = await self.emit('event-1')
        second = await self.emit('event-2')
        self.assertEqual([run['status'] for run in first], ['queued', 'queued'])
        self.assertEqual([run['status'] for run in second], ['skipped', 'skipped'])
        self.assertEqual([run['active_id'] for run in second], [run['id'] for run in first])

        self.runtime.store.execute("UPDATE automation_runs SET status='done'")
        repeated = await self.emit('event-2')
        self.assertTrue(all(run['duplicate'] and run['status'] == 'skipped' for run in repeated))

    async def test_durable_emit_retries_after_partial_fanout_without_duplicating_wake(self):
        self.save_script('queue')
        self.binding('a_wake', wake=True)
        self.binding('script')
        with self.runtime.store.db:
            self.runtime.store.db.executemany(
                "INSERT INTO automation_runs(id,script_id,binding_id,version,status,queued,input) "
                "VALUES (?, 'example', '', '', 'queued', 0, '{}')",
                ((f'prior-{index}',) for index in range(100)),
            )

        async def publish():
            return await self.service.sources.emit(
                'demo', 'changed.entity', {}, uid='durable', retry_on_full=True)

        with self.assertRaises(TriggerQueueFull):
            await publish()
        wake = self.runtime.store.one("SELECT id FROM automation_runs WHERE binding_id='a_wake'")
        self.assertIsNotNone(wake)
        self.assertIsNone(self.runtime.store.one("SELECT id FROM automation_runs WHERE binding_id='script'"))
        self.runtime.store.execute("UPDATE automation_runs SET status='done' WHERE id='prior-0'")
        results = await publish()
        self.assertEqual(results[0]['id'], wake['id'])
        self.assertTrue(results[0]['duplicate'])
        self.assertEqual(results[1]['status'], 'queued')

    async def test_broad_wildcard_uses_actual_event_family_matcher(self):
        def match(payload, params):
            return payload['value'] >= params['minimum']

        self.service.sources.declare('demo', 'changed.*', 'Changed', {}, {}, match=match)
        self.binding('script', source='demo.*', params={'minimum': 10})
        self.listeners(('watch', {'source': 'demo.*', 'source_params': {'minimum': 10}}))

        self.assertEqual(await self.emit('too-low', value=9), [])
        listener, script = await self.emit('high', value=10)
        self.assertEqual(listener['listener_id'], 'watch')
        self.assertEqual(self.service.detail(script['id'])['binding_id'], 'script')

    async def test_inactive_and_failing_listeners_do_not_stop_fanout(self):
        modes = []

        def match(payload, params):
            mode = params.get('mode')
            modes.append(mode)
            if mode:
                raise ValueError(mode)
            return True

        self.service.sources.declare('demo', 'changed.*', 'Changed', {}, {}, match=match)
        self.binding('script')
        self.listeners(
            ('expired', {'expires_at': 0, 'source_params': {'mode': 'expired'}}),
            ('disabled', {'enabled': False, 'source_params': {'mode': 'disabled'}}),
            ('broken_match', {'source_params': {'mode': 'broken_match'}, 'block_scripts': True}),
            ('broken_wake', {'prompt': ''}),
            ('healthy', {}),
        )

        listener, script = await self.emit('event')
        self.assertEqual(listener['listener_id'], 'healthy')
        self.assertEqual(self.service.detail(script['id'])['binding_id'], 'script')
        self.assertEqual(modes, ['broken_match', None, None, None])
        errors = self.runtime.store.rows("SELECT id FROM logs WHERE event='listener.dispatch.failed'")
        self.assertEqual(len(errors), 2)

    async def test_once_listener_blocks_only_the_event_it_accepted(self):
        self.binding('permanent_wake', wake=True)
        self.binding('script')
        self.listeners(('once', {'once': True, 'block_scripts': True}))

        first, permanent = await self.emit('event-1')
        self.assertEqual(first['listener_id'], 'once')
        self.assertEqual(self.service.detail(permanent['id'])['binding_id'], 'permanent_wake')
        repeated = await self.emit('event-1')
        self.assertEqual([run['id'] for run in repeated], [first['id'], permanent['id']])
        self.assertTrue(all(run['duplicate'] for run in repeated))

        next_event = await self.emit('event-2')
        self.assertEqual([self.service.detail(run['id'])['binding_id'] for run in next_event],
                         ['permanent_wake', 'script'])
