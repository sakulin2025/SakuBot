import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from sakubot.config import Settings
from sakubot.conversation import Conversation
from sakubot.plugin import Invocation
from sakubot.store import Store
from sakubot.wake_routing import activate, change_source


class WakeRoutingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        self.addCleanup(self.store.db.close)
        self.settings = Settings(conversation={'source_change_enabled': True})
        self.runtime = NS(
            store=self.store,
            config=NS(settings=self.settings),
            current_run=None,
            live=Mock(),
            chat=Mock(),
            registry=NS(),
            conversation=None,
        )
        self.conversation = Conversation(self.runtime)
        self.runtime.conversation = self.conversation
        self.conversation.declare('chat', 'alpha', 'Alpha', {})
        self.conversation.declare('chat', 'bravo', 'Bravo', {})
        self.conversation.declare('chat', 'charlie', 'Charlie', {})

    def wake(self, source, *, status='running', **meta):
        return self.store.event('wake', 'chat', 'hello', target='main', status=status,
                                meta={'conversation_source': source, 'role': 'user', **meta})

    def invoke(self, event, run_id):
        self.runtime.current_run = {'id': run_id, 'started': 1.0}
        return Invocation(run_id, 'main', metadata={'wake_events': [event]})

    def activate_wake(self, source, run_id):
        event = self.wake(source)
        invocation = self.invoke(event, run_id)
        return activate(self.runtime, event, invocation), invocation

    def test_trusted_fallback_skips_notice_and_updates_wake_baseline(self):
        self.settings.conversation_source_fallback['chat.bravo'] = True
        self.settings.conversation_source_trust['chat.bravo'] = True
        self.activate_wake('chat.alpha', 'first')
        event, invocation = self.activate_wake('chat.bravo', 'second')
        self.assertNotIn('source_change_notice', json.loads(event['meta']))
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')
        event, invocation = self.activate_wake('chat.alpha', 'third')
        self.assertEqual(json.loads(event['meta'])['source_change_notice']['previous'], 'chat.bravo')
        self.assertIsNone(change_source(self.runtime, 'chat.bravo', invocation, explicit=True)[1])
        self.settings.conversation_source_trust['chat.bravo'] = False
        event, _ = self.activate_wake('chat.bravo', 'fourth')
        self.assertIn('source_change_notice', json.loads(event['meta']))

    def test_background_source_change_does_not_remind_when_original_source_wakes(self):
        self.activate_wake('chat.alpha', 'first')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')

        # A background or side effect changes the persisted response route
        # without activating a new wake source.
        self.conversation.select('chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')

        event, invocation = self.activate_wake('chat.alpha', 'second')
        data = json.loads(event['meta'])
        self.assertNotIn('source_change_notice', data)
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(self.runtime.current_run['wake_source'], 'conversation:chat.alpha')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertEqual(invocation.metadata['_reply_location']['source_id'], 'chat.alpha')

    def test_switch_between_activated_wakes_reminds_with_previous_wake_source(self):
        self.activate_wake('chat.alpha', 'first')
        event = self.wake('chat.bravo')
        invocation = self.invoke(event, 'second')
        invocation.send_result_to_source = False
        event = activate(self.runtime, event, invocation)
        notice = json.loads(event['meta'])['source_change_notice']
        self.assertEqual(notice['previous'], 'chat.alpha')
        self.assertEqual(notice['current'], 'chat.bravo')
        self.assertEqual(notice['mode'], 'context')
        self.assertIn('Alpha', notice['text'])
        self.assertIn('Bravo', notice['text'])
        self.assertFalse(invocation.send_result_to_source)
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.runtime.current_run['wake_source'], 'conversation:chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')

    def test_reminder_still_occurs_when_route_was_already_changed_by_side_effect(self):
        self.activate_wake('chat.alpha', 'first')
        self.conversation.select('chat.bravo')
        event, _ = self.activate_wake('chat.bravo', 'second')
        notice = json.loads(event['meta'])['source_change_notice']
        self.assertEqual(notice['previous'], 'chat.alpha')
        self.assertEqual(notice['current'], 'chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.runtime.current_run['wake_source'], 'conversation:chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')

    def test_explicit_selection_reminds_without_advancing_last_wake_source(self):
        alpha_event, _ = self.activate_wake('chat.alpha', 'first')
        invocation = Invocation('explicit', 'main', send_result_to_source=False,
                                metadata={'wake_events': [alpha_event], '_main_event_id': alpha_event['id']})
        self.runtime.current_run = {'id': invocation.run_id, 'started': 1.0}
        changed, notice = change_source(self.runtime, 'chat.bravo', invocation, explicit=True)
        self.assertTrue(changed)
        self.assertEqual(notice['previous'], 'chat.alpha')
        self.assertEqual(notice['current'], 'chat.bravo')
        self.assertFalse(invocation.send_result_to_source)
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.runtime.current_run['wake_source'], 'conversation:chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')

        event, invocation = self.activate_wake('chat.alpha', 'second')
        self.assertNotIn('source_change_notice', json.loads(event['meta']))
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')

    def test_temporary_wake_marks_run_and_restores_source_without_bumping_usage(self):
        from sakubot.wake_routing import restore_temporary
        self.activate_wake('chat.alpha', 'first')
        alpha_used = self.conversation.last_used_at('chat.alpha')
        event = self.wake('chat.bravo', temporary_wake=True)
        invocation = self.invoke(event, 'temporary')
        event = activate(self.runtime, event, invocation)
        notice = json.loads(event['meta'])['source_change_notice']
        self.assertEqual((notice['previous'], notice['current']), ('chat.alpha', 'chat.bravo'))
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(invocation.metadata['_reply_location']['source_id'], 'chat.bravo')
        self.assertEqual(invocation.metadata['_temporary_wake']['return_source'], 'chat.alpha')
        self.assertEqual(invocation.metadata['_temporary_wake']['target'], 'chat.bravo')
        self.assertTrue(self.runtime.current_run['_temporary_wake'])
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')
        self.assertIsNotNone(self.conversation.last_used_at('chat.bravo'))

        self.assertTrue(restore_temporary(self.runtime, invocation))
        self.assertEqual(self.conversation.current_source(), 'chat.alpha')
        self.assertEqual(invocation.metadata['_reply_location'], {'source_id': 'chat.alpha', 'context': {}})
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_used_at('chat.alpha'), alpha_used)

    def test_temporary_wake_manual_source_switch_skips_restore(self):
        from sakubot.wake_routing import restore_temporary
        self.activate_wake('chat.alpha', 'first')
        event = self.wake('chat.bravo', temporary_wake=True)
        invocation = self.invoke(event, 'temporary')
        activate(self.runtime, event, invocation)
        alpha_used = self.conversation.last_used_at('chat.alpha')
        change_source(self.runtime, 'chat.charlie', invocation, explicit=True)
        self.assertEqual(self.conversation.current_source(), 'chat.charlie')
        self.assertTrue(invocation.metadata['_manual_source_change'])
        self.assertFalse(restore_temporary(self.runtime, invocation))
        self.assertEqual(self.conversation.current_source(), 'chat.charlie')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')
        self.assertEqual(self.conversation.last_used_at('chat.alpha'), alpha_used)

    def test_temporary_wake_is_not_absorbed_and_temporary_run_absorbs_nothing(self):
        from sakubot.wake_routing import absorbable_wakes
        self.activate_wake('chat.alpha', 'normal')
        event = self.wake('chat.bravo', temporary_wake=True, status='pending',
                          insertion_mode='next_boundary', insertion_run_id='normal')
        invocation = Invocation('normal', 'main', metadata={'wake_events': [event]})
        self.assertEqual(absorbable_wakes(self.runtime, invocation), [])

        self.runtime.current_run = {'id': 'other'}
        normal = self.wake('chat.alpha', status='pending', insertion_mode='next_boundary',
                           insertion_run_id='other')
        self.runtime.current_run = {'id': 'other', '_temporary_wake': True}
        invocation = Invocation('other', 'main', metadata={'wake_events': [normal]})
        self.assertEqual(absorbable_wakes(self.runtime, invocation), [])

    def test_temporary_mode_and_custom_template_are_preserved(self):
        self.settings.conversation.source_change_mode = 'temporary'
        self.settings.conversation.source_change_template = '{{ previous_source.id }} -> {{ current_source.id }}'
        self.activate_wake('chat.alpha', 'first')
        event, _ = self.activate_wake('chat.bravo', 'second')
        notice = json.loads(event['meta'])['source_change_notice']
        self.assertEqual(notice['text'], 'chat.alpha -> chat.bravo')
        self.assertEqual(notice['mode'], 'temporary')

    def test_first_claim_does_not_become_its_own_previous_source(self):
        from sakubot.wake_routing import restore_temporary
        self.conversation.select('chat.alpha')
        self.wake('chat.bravo', status='pending', temporary_wake=True)
        event = self.store.claim()
        inv = self.invoke(event, 'first')
        activated = activate(self.runtime, event, inv)
        self.assertEqual(json.loads(activated['meta'])['source_change_notice']['previous'], 'chat.alpha')
        restore_temporary(self.runtime, inv)
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')

    def test_first_regular_wake_uses_previous_persistent_event(self):
        self.wake('chat.alpha', status='done')
        self.wake('chat.charlie', status='done', temporary_wake=True)
        event, _ = self.activate_wake('chat.bravo', 'first')
        self.assertEqual(json.loads(event['meta'])['source_change_notice']['previous'], 'chat.alpha')

    def test_legacy_state_infers_latest_activated_external_wake(self):
        self.conversation.select('chat.bravo')
        later_id = self.wake('chat.bravo', status='done')
        earlier_id = self.wake('chat.alpha', status='done')
        self.store.execute("INSERT INTO runs (id,event_id,started,status) VALUES (?,?,?,?)",
                           ('bravo-run', later_id['id'], 10.0, 'done'))
        self.store.execute("INSERT INTO runs (id,event_id,started,status) VALUES (?,?,?,?)",
                           ('alpha-run', earlier_id['id'], 20.0, 'done'))
        self.wake('chat.charlie', status='pending')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.alpha')

    def test_legacy_state_falls_back_to_current_without_activated_wake(self):
        self.conversation.select('chat.charlie')
        self.wake('chat.alpha', status='pending')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.charlie')

    def test_source_migration_maps_current_and_last_wake(self):
        self.store.kv_set('conversation.current', 'chat.alpha')
        self.store.kv_set('conversation.last_wake_source', 'chat.alpha')
        self.store.kv_set('conversation.source_last_used', {'chat.alpha': 123.5})
        self.conversation.migrate_source('chat.alpha', 'chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')
        self.assertEqual(self.conversation.last_used_at('chat.bravo'), 123.5)
        self.assertIsNone(self.conversation.last_used_at('chat.alpha'))

    def test_source_migration_maps_inferred_legacy_wake(self):
        self.store.kv_set('conversation.current', 'chat.alpha')
        self.wake('chat.alpha', status='done')
        self.conversation.migrate_source('chat.alpha', 'chat.bravo')
        self.assertEqual(self.store.kv_get(self.conversation.LAST_WAKE_SOURCE_KEY), 'chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')
        self.assertIsNotNone(self.conversation.last_used_at('chat.bravo'))

    def test_last_used_at_tracks_activation_and_selection(self):
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        self.assertIsNone(catalog['chat.alpha']['last_used_at'])
        self.assertIsNone(catalog['chat.bravo']['last_used_at'])

        self.activate_wake('chat.alpha', 'first')
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        alpha_used = catalog['chat.alpha']['last_used_at']
        self.assertIsNotNone(alpha_used)
        self.assertIsNone(catalog['chat.bravo']['last_used_at'])

        self.conversation.select('chat.bravo')
        catalog = {item['id']: item for item in self.conversation.catalog()['items']}
        bravo_used = catalog['chat.bravo']['last_used_at']
        self.assertIsNotNone(bravo_used)
        self.assertGreaterEqual(bravo_used, alpha_used)

        # Waking the same source again advances its timestamp even when the
        # persisted response route does not change.
        earlier = alpha_used
        self.activate_wake('chat.alpha', 'second')
        self.assertGreaterEqual(self.conversation.last_used_at('chat.alpha'), earlier)

    def test_last_used_at_infers_existing_activated_wake_and_delivery(self):
        self.wake('chat.alpha', status='done')
        self.store.execute("INSERT INTO deliveries(id,target,text,action,params,status,error,at) VALUES (?,?,?,?,?,?,?,?)",
            ('d1', 'chat.bravo', 'x', 'conversation.text', '{}', 'sent', '', 200.0))
        self.assertEqual(self.conversation.last_used_at('chat.alpha'),
                         self.store.one("SELECT at FROM events WHERE kind='wake'")['at'])
        self.assertEqual(self.conversation.last_used_at('chat.bravo'), 200.0)
        self.assertIsNone(self.conversation.last_used_at('chat.charlie'))


if __name__ == '__main__':
    unittest.main()
