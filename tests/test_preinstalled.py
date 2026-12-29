import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot import preinstalled, plugin_git
from sakubot.components import builtin
from sakubot.store import Store


class PreinstalledTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Store(root)
        self.addCleanup(self.store.db.close)
        self.config = SimpleNamespace(root=root, fresh_install=False)
        self.plugins = root / 'plugins'
        self.plugins.mkdir()
        packages = root / 'bundles'
        for name in preinstalled.IDS:
            package = packages / name
            package.mkdir(parents=True)
            (package / '__init__.py').write_text('# bundled')
            (package / 'plugin.json').write_text(json.dumps({'name': name}))
        (packages / 'sources.json').write_text(json.dumps({
            name: {'url': f'https://example.org/sbp-{name}.git', 'ref': 'main',
                   'ref_kind': 'branch', 'commit': 'a' * 40, 'subdir': ''}
            for name in preinstalled.IDS}))
        self.enterContext(patch.object(preinstalled, 'PACKAGES', packages))

    def test_retired_bundle_keeps_installed_program_and_git_source(self):
        self.assertNotIn('minecraft_status', preinstalled.IDS)
        program = self.plugins / 'minecraft_status'
        program.mkdir()
        (program / '__init__.py').write_text('# keep')
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': ['minecraft_status'],
                                             'messaging_converted': True})
        plugin_git.save_sources(self.store, {'minecraft_status': {'commit': 'a' * 40}})
        preinstalled.bootstrap(self.config, self.store)
        self.assertNotIn('minecraft_status', self.store.kv_get(preinstalled.KEY)['ids'])
        self.assertEqual((program / '__init__.py').read_text(), '# keep')
        self.assertIn('minecraft_status', plugin_git.load_sources(self.store))
        with self.assertRaisesRegex(ValueError, '不属于预装插件'):
            preinstalled.reinstall_source(self.config, 'minecraft_status')

    def test_fresh_and_deleted(self):
        self.config.fresh_install = True
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(set(preinstalled.IDS), {p.name for p in self.plugins.iterdir()})
        sources = plugin_git.load_sources(self.store)
        self.assertEqual(set(sources), set(preinstalled.IDS))
        self.assertEqual(sources['qq']['commit'], 'a' * 40)
        state = self.store.kv_get(preinstalled.KEY)
        for name in ('qq', 'mattermost'):
            self.assertFalse(builtin(name))
            (self.plugins / name).rename(self.config.root / name)
            state['ids'].remove(name)
        self.store.kv_set(preinstalled.KEY, state)
        preinstalled.bootstrap(self.config, self.store)
        for name in ('qq', 'mattermost'):
            self.assertFalse((self.plugins / name).exists())

    def test_upgrade_preserves_existing_program_and_plugin_state(self):
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': ['mattermost']})
        self.store.kv_set('qq:custom', 'saved')
        (self.plugins / 'qq').mkdir()
        local = self.plugins / 'qq/__init__.py'
        local.write_text('# local')
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(local.read_text(), '# local')
        self.assertEqual(self.store.kv_get('qq:custom'), 'saved')
        self.assertEqual((self.plugins / 'mattermost/__init__.py').read_text(), '# bundled')
        self.assertEqual(set(self.store.kv_get(preinstalled.KEY)['ids']), {'qq', 'mattermost'})
        self.assertEqual({p.name for p in self.plugins.iterdir()}, {'qq', 'mattermost'})

        self.assertEqual(plugin_git.load_sources(self.store)['mattermost']['commit'], 'a' * 40)

    def test_legacy_binding_marks_changed_source_and_respects_replacement(self):
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'messaging_converted': True,
                                            'ids': ['qq', 'mattermost', 'ssh_devices']})
        (self.plugins / 'qq').mkdir()
        (self.plugins / 'qq/__init__.py').write_text('# edited')
        custom = {'url': 'https://example.org/custom.git'}
        plugin_git.save_sources(self.store, {'mattermost': custom})
        preinstalled.bootstrap(self.config, self.store)
        sources = plugin_git.load_sources(self.store)
        self.assertEqual(sources['qq']['commit'], '')
        self.assertEqual(sources['qq']['program_hash'], '')
        self.assertEqual(sources['mattermost'], custom)
        self.assertNotIn('ssh_devices', sources)
        plugin_git.save_sources(self.store, {})
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(plugin_git.load_sources(self.store), {})

    def test_existing_mimo_binds_after_initial_repository_migration(self):
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': ['qq'],
                                            'messaging_converted': True, 'repositories_bound': True})
        self.store.kv_set('mimo_audio:custom', 'saved')
        local = self.plugins / 'mimo_audio'
        local.mkdir()
        (local / '__init__.py').write_text('# bundled')
        (local / 'plugin.json').write_text('{"name":"mimo_audio"}')
        preinstalled.bootstrap(self.config, self.store)
        sources = plugin_git.load_sources(self.store)
        self.assertEqual(set(sources), {'mimo_audio'})
        self.assertEqual(sources['mimo_audio']['commit'], 'a' * 40)
        self.assertEqual(self.store.kv_get('mimo_audio:custom'), 'saved')
        plugin_git.save_sources(self.store, {})
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(plugin_git.load_sources(self.store), {})
