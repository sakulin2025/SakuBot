import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sakubot.config import Config
from sakubot.planning_overview import overview
from sakubot.runtime import Runtime
from sakubot.store import Store, encode
from sakubot.system.arrangements.rules import validate as arrangement_definition
from sakubot.system.arrangements.service import ACTIVITY_COOLDOWN_MINUTES, Arrangements
from sakubot.system.timers.service import TimerSources
from sakubot.system.timers.timing import validate as timer_definition


class PlanningOverviewTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=directory, TZ="Asia/Shanghai"))
        config = Config()
        store = Store(config.root)
        self.addCleanup(store.db.close)
        self.runtime = Runtime(config, store)
        self.runtime.model = SimpleNamespace(settings=config.settings)
        plugin = SimpleNamespace(runtime=self.runtime)
        self.arrangements = Arrangements(plugin)
        self.timers = TimerSources(plugin)
        self.now = datetime(2030, 6, 2, 16, tzinfo=timezone.utc).timestamp()
        self.configure(start_time='00:00', end_time='23:59')

    def test_main_window_is_same_day_and_uses_system_timezone(self):
        for end in ('09:00', '08:59'):
            with self.assertRaisesRegex(ValueError, '晚于'):
                self.configure(start_time='09:00', end_time=end)
        with self.assertRaisesRegex(ValueError, '系统维护'):
            self.configure(timezone='UTC')
        self.assertEqual(self.configure(start_time='09:00', end_time='09:01')['data']['timezone'], 'Asia/Shanghai')
        self.assertEqual(arrangement_definition({'name': 'night', 'start_time': '23:00', 'end_time': '03:00'})['end_time'], '03:00')

    def configure(self, **definition):
        return self.arrangements.configure(definition, self.arrangements.config()['version'])

    def arrangement(self, name, *, enabled=True):
        self.runtime.store.execute('INSERT INTO arrangements VALUES (?,?,1)',
                                   (name, encode(arrangement_definition({'name': name, 'enabled': enabled}))))

    def timer(self, name, at, *, enabled=True, completed=False):
        data = timer_definition({'name': name, 'enabled': enabled, 'timing': 'interval'})
        self.runtime.store.execute('INSERT INTO timer_sources(id,data,version,next_at,completed) VALUES(?,?,1,?,?)',
                                   (name, encode(data), at, int(completed)))

    def overview(self, now=None):
        return overview(self.arrangements, self.timers, now=self.now if now is None else now)

    def test_today_timeline_orders_clocks_and_keeps_enabled_arrangements_when_paused(self):
        self.arrangement('阅读')
        self.arrangement('写作', enabled=False)
        self.runtime.store.execute('UPDATE arrangement_settings SET next_at=?', (self.now + 600,))
        self.timer('下午提醒', self.now + 3600)
        self.timer('近期提醒', self.now + 300)
        self.timer('已关闭', self.now + 60, enabled=False)
        self.timer('已完成', self.now + 60, completed=True)
        self.timer('明天提醒', self.now + 86400)

        projected = self.overview()
        self.assertEqual(projected['timezone'], 'Asia/Shanghai')
        self.assertEqual(projected['status'], 'running')
        self.assertEqual([item['id'] for item in projected['items']], ['近期提醒', 'random', '下午提醒'])
        self.assertEqual(projected['arrangements'], [{'id': '阅读', 'name': '阅读'}])

        self.configure(enabled=False)
        projected = self.overview()
        self.assertEqual(projected['status'], 'paused')
        self.assertEqual([item['id'] for item in projected['items']], ['近期提醒', '下午提醒'])
        self.assertEqual(projected['arrangements'], [{'id': '阅读', 'name': '阅读'}])

    def test_single_unmet_condition_retains_display_name_operator_and_value(self):
        states = self.runtime.states
        identifier = states.declare('sample', 'availability', '工作状态', values={'idle': '空闲', 'busy': '忙碌'})
        states.update(identifier, 'busy', by='sample')
        self.configure(state_conditions=[{'state_id': identifier, 'operator': 'eq', 'value': 'idle'}])
        self.assertEqual(self.overview()['condition'], {
            'name': '工作状态', 'status': 'valid', 'operator': 'eq', 'expected': 'idle',
            'labels': {'idle': '空闲', 'busy': '忙碌'},
        })
        self.configure(state_conditions=[{'state_id': identifier, 'operator': 'ne', 'value': 'busy'}])
        self.assertEqual(self.overview()['status'], 'conditions')
        self.assertEqual(self.overview()['condition']['operator'], 'ne')

    def test_due_round_waits_for_main_run_and_cooldown(self):
        self.arrangement('阅读')
        self.runtime.store.execute('UPDATE arrangement_settings SET next_at=?', (self.now,))
        activity = self.runtime.main_activity
        activity.begin('main-run', self.now - 20)
        with patch('sakubot.system.arrangements.service.time.time', return_value=self.now):
            self.arrangements.tick()
        self.assertEqual(self.overview()['status'], 'activity_cooldown')
        self.assertEqual(self.arrangements.history()['items'], [])

        activity.finish('main-run', 'done', self.now)
        resume = self.now + ACTIVITY_COOLDOWN_MINUTES * 60
        with patch('sakubot.system.arrangements.service.time.time', return_value=resume - 1):
            self.arrangements.tick()
        self.assertEqual(self.overview(resume - 1)['items'], [])
        self.assertEqual(self.arrangements.config()['next_at'], self.now)
        self.assertEqual(self.arrangements.history()['items'], [])

        with patch('sakubot.system.arrangements.service.time.time', return_value=resume):
            self.arrangements.tick()
        self.assertEqual(self.arrangements.history()['items'][0]['data']['reason'], 'triggered')
        self.assertGreater(self.arrangements.config()['next_at'], resume)

    def test_priority_levels_migrate_once(self):
        store = self.runtime.store
        store.execute("DELETE FROM kv WHERE key='arrangements.priority_levels_v1'")
        for value in (1, 5, 12.5):
            data = arrangement_definition({'name': str(value)})
            store.execute('INSERT INTO arrangements VALUES (?,?,1)', (str(value), encode({**data, 'priority': value})))
        migrated = Arrangements(self.arrangements.plugin)
        self.assertEqual([(r['data']['priority'], r['version']) for r in migrated.items()], [(3, 2)] * 3)
        store.execute("UPDATE arrangements SET data=json_set(data,'$.priority',5)")
        restarted = Arrangements(self.arrangements.plugin)
        self.assertEqual([r['data']['priority'] for r in restarted.items()], [5] * 3)
        for invalid in (0, 6, 2.5, True):
            with self.assertRaises(ValueError):
                arrangement_definition({'name': '阅读', 'priority': invalid})

    def test_unlimited_still_counts_rounds(self):
        self.arrangement('阅读')
        store = self.runtime.store
        store.execute("UPDATE arrangements SET data=json_set(data,'$.daily_max',null)")
        for now in (self.now, self.now + 60):
            store.execute('UPDATE arrangement_settings SET next_at=?', (now,))
            with patch('sakubot.system.arrangements.service.time.time', return_value=now):
                self.arrangements.tick()
        item = self.arrangements.evaluate(now)['items'][0]
        self.assertTrue(item['eligible'])
        self.assertEqual(item['today_count'], 2)
        store.execute("UPDATE arrangements SET data=json_set(data,'$.daily_max',1)")
        self.assertEqual(self.arrangements.evaluate(now)['items'][0]['reason'], 'daily_limit')
