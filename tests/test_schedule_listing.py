import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot.calendar.schedules import schedule_page
from sakubot.calendar.service import CalendarService
from sakubot.store import Store


class ScheduleListingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = Store(Path(folder.name))
        self.addCleanup(store.db.close)
        self.service = CalendarService(SimpleNamespace(store=store))
        self.service.ensure_calendar('personal', '个人')
        self.service.ensure_calendar('work', '工作')
        clock = patch('sakubot.calendar.schedules.datetime')
        clock.start().now.return_value = datetime.fromisoformat('2026-06-24T00:30:00+00:00')
        self.addCleanup(clock.stop)

    def save(self, identifier, start, *, calendar_id='personal', **data):
        return self.service.save('schedule', {'title': identifier, 'start': start, **data},
                                 key=identifier, calendar_id=calendar_id)

    def override(self, ref, **data):
        self.service.document(ref, 'calendar', 'override', action='set', value=data)

    def query(self, **filters):
        return schedule_page(self.service, **filters)

    def test_default_starts_at_current_instant_and_has_no_future_cutoff(self):
        self.save('earlier', '2026-06-24T08:29:59')
        self.save('exactly-now', '2026-06-24T08:30:00')
        self.save('later-today', '2026-06-24T08:30:01')
        self.save('cancelled', '2026-06-24T09:00:00', cancelled=True)
        self.save('hidden', '2026-06-24T10:00:00', visible=False)
        self.save('far-away', '2040-01-01T00:00:00Z')
        self.assertEqual([row['id'] for row in self.query()['items']], ['later-today', 'far-away'])
        shown = self.query(include_cancelled=True)['items']
        self.assertEqual([row['id'] for row in shown], ['later-today', 'cancelled', 'far-away'])
        self.assertTrue(shown[1]['matched_cancelled'])

    def test_specific_time_range_search_and_calendar_filter_apply_before_paging(self):
        self.save('past', '2026-02-12T09:00:00', title='过去的行程')
        self.save('different-calendar', '2026-02-12T10:15:00', calendar_id='work', description='Read brief')
        self.save('first', '2026-02-12T02:15:00Z', description='READ Brief')
        self.save('second', '2026-02-12T10:30:00', title='Read brief')
        self.save('too-late', '2026-02-12T10:30:01', category='read brief')
        filters = dict(start='2026-02-12T10:15', end='2026-02-12T10:30', query='  read brief ',
                       calendar_id='personal', page_size=1)
        first = self.query(**filters)
        self.assertEqual(first['total'], 2)
        self.assertEqual(first['items'][0]['id'], 'first')
        last = self.query(**filters, page=9)
        self.assertEqual(last['page'], 2)
        self.assertEqual(last['items'][0]['id'], 'second')
        with self.assertRaises(ValueError):
            self.query(start='2026-03-01T10:00', end='2026-03-01T09:00')

    def test_repeats_find_the_next_actual_occurrence_and_respect_overrides(self):
        self.save('ongoing', '2026-06-20T09:00:00', end='2026-06-20T10:00:00', repeat={'freq': 'daily'})
        self.save('expired', '2026-06-20T09:00:00', repeat={'freq': 'daily', 'count': 3})
        self.override('ongoing@2026-06-24', cancelled=True)
        self.override('ongoing@2026-06-23', start='2026-06-24T12:00:00', end='2026-06-24T13:00:00')
        rows = self.query()['items']
        self.assertEqual([(row['id'], row['matched_start']) for row in rows], [('ongoing', '2026-06-24T12:00:00+08:00')])
        shown, = self.query(include_cancelled=True)['items']
        self.assertEqual(shown['matched_start'], '2026-06-24T09:00:00+08:00')
        self.assertTrue(shown['matched_cancelled'])
        self.assertEqual(self.query(start='2026-06-24T08:30', end='2026-06-24T11:00')['items'], [])
