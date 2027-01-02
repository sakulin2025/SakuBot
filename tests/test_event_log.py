import tempfile
import unittest
from pathlib import Path

from sakubot.event_log import list_events, list_wakes, wake_cursor
from sakubot.store import Store, encode


class EventLogTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.root.name))
        self.addCleanup(self.root.cleanup)
        self.addCleanup(self.store.db.close)

    def test_card_uses_event_text_and_absorbed_run_counts(self):
        primary = self.store.event('wake', 'web-chat', 'first')
        absorbed = self.store.event('wake', 'web-chat', 'second', meta={'absorbed_run_id': 'run'})
        self.store.execute("INSERT INTO runs (id,event_id,started,status,summary) VALUES ('run',?,1,'done',?)",
                           (primary['id'], encode({'display_text': 'old prompt', 'injection_count': 3, 'tool_count': 4})))
        for result in (list_events(self.store, 0, 10, '', '', ''), list_wakes(self.store, '', 10, '', '')):
            by_id = {row['id']: row for row in result['items']}
            row = by_id[absorbed['id']]
            self.assertEqual((row['text'], row['run_id'], row['injection_count'], row['tool_count']), ('second', 'run', 3, 4))
            self.assertNotIn('display_text', row)

    def test_wake_log_paginates_mixed_rows_through_equal_times(self):
        event = self.store.event('wake', 'web-chat', 'event')
        self.store.execute('UPDATE events SET at=1 WHERE id=?', (event['id'],))
        self.store.execute("INSERT INTO runs (id,started,status,trace,summary) VALUES ('agent',1,'done',?,'[]')",
                           (encode({'wake_goal': 'agent goal'}),))
        first = list_wakes(self.store, '', 1, '', '')
        self.assertEqual(first['items'][0]['text'], 'agent goal')
        self.assertIsNone(first['items'][0]['injection_count'])
        second = list_wakes(self.store, first['next_before'], 1, '', '')
        self.assertEqual(second['items'][0]['id'], event['id'])
        self.assertIsNone(second['next_before'])

    def test_non_finite_or_invalid_wake_cursor_is_rejected(self):
        for cursor in ('[NaN,"x"]', '[Infinity,"x"]', '[true,"x"]', '[1,2]', 'null'):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                wake_cursor(cursor)

    def test_wake_filter_scans_past_invalid_and_nonmatching_candidates(self):
        for index, trace in enumerate(('{"wake_goal":"needle A"}', '{"agent_id":"needle B"}',
                                       'invalid', '{}', '{"wake_goal":"other"}')):
            self.store.execute('INSERT INTO runs (id,started,status,trace) VALUES (?,?,?,?)',
                               (str(index), index + 1, 'done', trace))
        first = list_wakes(self.store, '', 1, 'done', 'needle')
        self.assertEqual(first['items'][0]['id'], 'agent:1')
        second = list_wakes(self.store, first['next_before'], 1, 'done', 'needle')
        self.assertEqual(second['items'][0]['text'], 'needle A')
        self.assertIsNone(second['next_before'])
