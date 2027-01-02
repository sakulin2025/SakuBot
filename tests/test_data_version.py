import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sakubot import __version__
from sakubot.data_version import guard, guard_worker
from sakubot.boot_updates import BootUpdates


class DataVersionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.marker = self.data / 'sakubot.version'

    def test_first_start_upgrade_and_restart(self):
        guard(self.data, '1.9.9', record=True)
        guard(self.data, '1.10.0', record=True)
        stamp = self.marker.stat().st_mtime_ns
        guard(self.data, '1.10.0', record=True)
        self.assertEqual(self.marker.stat().st_mtime_ns, stamp)
        self.assertEqual(self.marker.read_text().strip(), '1.10.0')

    def test_downgrade_and_explicit_override(self):
        self.marker.write_text('1.10.0')
        with self.assertLogs(level='WARNING') as logs, self.assertRaises(SystemExit):
            guard(self.data, '1.9.9', record=True)
        for text in ('1.10.0', '1.9.9', '备份', str(self.marker)):
            self.assertIn(text, logs.output[0])
        self.assertEqual(self.marker.read_text(), '1.10.0')
        self.marker.unlink()
        guard(self.data, '1.9.9', record=True)
        self.assertEqual(self.marker.read_text().strip(), '1.9.9')

    def test_invalid_marker_is_preserved(self):
        self.marker.write_text('bad')
        with self.assertLogs(level='WARNING'), self.assertRaises(SystemExit):
            guard(self.data, '1.10.0', record=True)
        self.assertEqual(self.marker.read_text(), 'bad')

    def test_trial_does_not_raise_floor(self):
        self.marker.write_text('1.0.0')
        with patch.dict(os.environ, SAKUBOT_DATA=str(self.data), SAKUBOT_TRIAL='test'):
            guard_worker()
            self.assertEqual(self.marker.read_text(), '1.0.0')
            del os.environ['SAKUBOT_TRIAL']
            guard_worker()
            self.assertEqual(self.marker.read_text().strip(), __version__)

    def test_downgrade_blocks_before_recovery(self):
        self.marker.write_text('99.0.0')
        boot = BootUpdates(self.data)
        boot.root.mkdir()
        boot.snapshot.write_bytes(b'backup')
        boot.save(trial='a'*32)
        with self.assertLogs(level='WARNING'), self.assertRaises(SystemExit):
            BootUpdates(self.data).select()
        self.assertFalse(boot.db.exists())
        self.assertEqual(boot.snapshot.read_bytes(), b'backup')
