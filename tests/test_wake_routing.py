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

    def test_temporary_mode_and_custom_template_are_preserved(self):
        self.settings.conversation.source_change_mode = 'temporary'
        self.settings.conversation.source_change_template = '{{ previous_source.id }} -> {{ current_source.id }}'
        self.activate_wake('chat.alpha', 'first')
        event, _ = self.activate_wake('chat.bravo', 'second')
        notice = json.loads(event['meta'])['source_change_notice']
        self.assertEqual(notice['text'], 'chat.alpha -> chat.bravo')
        self.assertEqual(notice['mode'], 'temporary')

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
        self.conversation.migrate_source('chat.alpha', 'chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')

    def test_source_migration_maps_inferred_legacy_wake(self):
        self.store.kv_set('conversation.current', 'chat.alpha')
        self.wake('chat.alpha', status='done')
        self.conversation.migrate_source('chat.alpha', 'chat.bravo')
        self.assertEqual(self.store.kv_get(self.conversation.LAST_WAKE_SOURCE_KEY), 'chat.bravo')
        self.assertEqual(self.conversation.current_source(), 'chat.bravo')
        self.assertEqual(self.conversation.last_wake_source(), 'chat.bravo')


if __name__ == '__main__':
    unittest.main()
