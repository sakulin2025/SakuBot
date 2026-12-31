import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sakubot.config import Config, Settings
from sakubot.local_time import local_zone, set_zone
from sakubot.system.timers.timing import validate
from sakubot.wake_content import friendly_time


class LocalTimeTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=root, TZ='America/New_York'))
        self.addCleanup(set_zone, local_zone().key)
        self.path = Path(root) / 'config.json'

    def test_detect_persist_change_and_override(self):
        config = Config()
        self.assertTrue(config.fresh_install)
        self.assertEqual(json.loads(self.path.read_text())['timezone'], 'America/New_York')
        os.environ['TZ'] = 'UTC'
        config = Config()
        self.assertEqual(config.public()['timezone'], 'America/New_York')
        before = friendly_time(1700000000)
        config.save(Settings(timezone='Asia/Tokyo'))
        self.assertNotEqual(before, friendly_time(1700000000))
        self.assertEqual(validate({'name': 'timer'})['timezone'], 'Asia/Tokyo')
        self.assertEqual(validate({'name': 'timer', 'timezone': 'UTC'})['timezone'], 'UTC')
        with self.assertRaises(ValueError):
            Settings(timezone='unknown/missing')

    def test_upgrade_keeps_schedule_zone_and_clock(self):
        self.path.write_text(json.dumps({'arrangement_schedule': {
            'version': 4, 'clock_version': 3, 'clock_deadline': 123,
            'data': {'timezone': 'Europe/Paris', 'start_time': '23:00', 'end_time': '04:00'},
        }}))
        config = Config()
        self.assertEqual(config.settings.timezone, 'Europe/Paris')
        self.assertEqual(config.settings.arrangement_schedule.clock_deadline, 123)
        self.assertNotIn('timezone', config.settings.arrangement_schedule.data)
        self.assertEqual(config.public()['arrangement_schedule']['timezone'], 'Europe/Paris')
