import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot.skills import Skills
from sakubot.store import Store


class SkillDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.loaded = {'demo'}
        self.registry = SimpleNamespace(loaded=lambda owner: owner in self.loaded, revision='initial', tools={})
        self.skills = Skills(SimpleNamespace(config=SimpleNamespace(root=self.root), store=self.store, registry=self.registry))
        self.plugin = self.root / 'plugins' / 'demo'

    def write_skill(self, path=None, *, content=None):
        path = path or self.plugin / 'skills' / 'example'
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text(content or '---\nname: Example\ndescription: Discovery regression\n---\nGuide\n')
        return path

    def test_startup_read_failure_is_retained_and_recovers_without_reload(self):
        directory = self.write_skill()
        with patch.object(self.skills, 'metadata', side_effect=FileNotFoundError('temporary mount read failure')):
            self.skills.discover('demo', self.plugin)
            self.assertEqual(self.skills.catalog(), [])
        self.assertIn('demo.example', self.skills.declarations)
        self.assertEqual([row['id'] for row in self.skills.errors], ['demo.example'])
        count = self.store.one("SELECT count(*) n FROM logs WHERE event='skill.invalid'")['n']
        self.assertEqual(count, 1, 'Repeated reads must not flood logs')
        self.assertEqual([row['id'] for row in self.skills.catalog()], ['demo.example'])
        self.assertEqual(self.skills.errors, [])
        self.assertEqual(self.skills.read('demo.example')['directory'], str(directory))
        self.assertEqual(self.store.one("SELECT count(*) n FROM logs WHERE event='skill.recovered'")['n'], 1)

    def test_unavailable_root_is_discovered_on_next_catalog(self):
        self.skills.discover('demo', self.plugin)
        self.assertEqual(self.skills.catalog(), [])
        self.write_skill()
        self.assertEqual([row['id'] for row in self.skills.catalog()], ['demo.example'])

    def test_directory_scan_failure_does_not_lose_existing_candidates(self):
        self.write_skill()
        self.skills.discover('demo', self.plugin)
        original = Path.iterdir
        def unavailable(path):
            if path == self.plugin / 'skills':
                raise PermissionError('temporary directory read error')
            return original(path)
        with patch.object(Path, 'iterdir', unavailable):
            self.assertEqual([row['id'] for row in self.skills.catalog()], ['demo.example'])
            self.assertEqual(self.skills.errors[0]['id'], 'demo.*')
        self.skills.catalog()
        self.assertEqual(self.skills.errors, [])

    def test_filtered_catalog_does_not_erase_admin_error_and_fix_recovers(self):
        directory = self.write_skill(content='---\nname: [broken\n---\n')
        self.skills.discover('demo', self.plugin)
        self.skills.catalog(visible=set())
        self.assertEqual(self.skills.errors[0]['id'], 'demo.example')
        self.assertIn('YAML', self.skills.errors[0]['error'])
        self.write_skill(directory)
        self.assertEqual(self.skills.catalog(visible=set()), [])
        self.assertEqual([row['id'] for row in self.skills.catalog()], ['demo.example'])
        self.assertEqual(self.skills.errors, [])

    def test_missing_entry_script_can_recover(self):
        directory = self.write_skill(content='---\nname: Example\ndescription: Missing script\nfunctions:\n  run:\n    path: scripts/run.py\n---\n')
        self.skills.discover('demo', self.plugin)
        self.assertEqual(self.skills.catalog(), [])
        self.assertEqual(len(self.skills.errors), 1)
        (directory / 'scripts').mkdir()
        (directory / 'scripts' / 'run.py').write_text('def run():\n    return {}\n')
        self.assertEqual(self.skills.read('demo.example')['functions']['run']['available'], True)
        self.assertEqual(self.skills.errors, [])

    def test_explicit_override_and_removal_survive_rescan(self):
        self.write_skill()
        explicit = self.write_skill(self.root / 'custom')
        self.skills.declare('demo', 'example', explicit)
        self.skills.discover('demo', self.plugin)
        self.assertEqual(self.skills.read('demo.example')['directory'], str(explicit))
        self.skills.remove('demo', 'example')
        self.assertEqual(self.skills.catalog(), [])
        self.skills.declare('demo', 'example', explicit)
        self.assertEqual(len(self.skills.catalog()), 1)

    def test_unload_and_deleted_directory_are_not_resurrected(self):
        directory = self.write_skill()
        self.skills.discover('demo', self.plugin)
        shutil.rmtree(directory)
        self.assertEqual(self.skills.catalog(), [])
        self.write_skill()
        self.assertEqual(len(self.skills.catalog()), 1)
        self.skills.remove_owner('demo')
        self.assertEqual(self.skills.catalog(), [])
        self.assertEqual(self.skills.errors, [])

    def test_removed_invalid_local_skill_clears_its_error(self):
        directory = self.write_skill(self.skills.root / 'local-example', content='invalid')
        self.assertEqual(self.skills.catalog(), [])
        self.assertEqual(len(self.skills.errors), 1)
        shutil.rmtree(directory)
        self.assertEqual(self.skills.catalog(), [])
        self.assertEqual(self.skills.errors, [])

    def test_auxiliary_directories_without_manifests_are_ignored(self):
        (self.plugin / 'skills' / 'assets').mkdir(parents=True)
        (self.skills.root / 'references').mkdir()
        self.skills.discover('demo', self.plugin)
        self.assertEqual(self.skills.catalog(), [])
        self.assertEqual(self.skills.errors, [])
