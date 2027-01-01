import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot import preinstalled, plugin_build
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
            name: {'package_id': preinstalled.package_id(name), 'version':'1.0.0',
                   'revision':1,'web':{'build':'none'}, 'sha256':'a'*64}
            for name in preinstalled.IDS}))
        self.enterContext(patch.object(preinstalled, 'PACKAGES', packages))

    def test_retired_bundle_keeps_installed_program_as_local(self):
        self.assertNotIn('minecraft_status', preinstalled.IDS)
        program = self.plugins / 'minecraft_status'
        program.mkdir()
        (program / '__init__.py').write_text('# keep')
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': ['minecraft_status'],
                                             'messaging_converted': True})
        plugin_build.save_sources(self.store, {'minecraft_status': {'commit': 'a' * 64}})
        preinstalled.bootstrap(self.config, self.store)
        self.assertNotIn('minecraft_status', self.store.kv_get(preinstalled.KEY)['ids'])
        self.assertEqual((program / '__init__.py').read_text(), '# keep')
        self.assertIn('minecraft_status', plugin_build.load_sources(self.store))

    def test_qualified_bundle_uses_short_runtime_id(self):
        packages = preinstalled.PACKAGES
        records = json.loads((packages / 'sources.json').read_text())
        for name in records:
            (packages / name).rename(packages / preinstalled.package_id(name))
        (packages / 'sources.json').write_text(json.dumps({v['package_id']:v for v in records.values()}))
        self.config.fresh_install = True
        for _ in range(2):
            preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(set(preinstalled.IDS), {p.name for p in self.plugins.iterdir()})
        self.assertEqual(plugin_build.load_sources(self.store)['qq']['marketplace']['package_id'], 'qq@sakulin2025')

    def test_fresh_and_deleted(self):
        self.config.fresh_install = True
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(set(preinstalled.IDS), {p.name for p in self.plugins.iterdir()})
        sources = plugin_build.load_sources(self.store)
        self.assertEqual(set(sources), set(preinstalled.IDS))
        self.assertEqual(sources['qq']['sha256'], 'a' * 64)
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

        self.assertEqual(plugin_build.load_sources(self.store)['mattermost']['sha256'], 'a' * 64)

    def test_legacy_binding_marks_changed_source_and_respects_replacement(self):
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'messaging_converted': True,
                                            'ids': ['qq', 'mattermost', 'ssh_devices']})
        (self.plugins / 'qq').mkdir()
        (self.plugins / 'qq/__init__.py').write_text('# edited')
        custom = {'url': 'https://example.org/custom.git'}
        plugin_build.save_sources(self.store, {'mattermost': custom})
        preinstalled.bootstrap(self.config, self.store)
        sources = plugin_build.load_sources(self.store)
        self.assertEqual(sources['qq']['sha256'], '')
        self.assertEqual(sources['qq']['program_hash'], '')
        self.assertEqual(sources['mattermost'], {})
        self.assertNotIn('ssh_devices', sources)
        plugin_build.save_sources(self.store, {})
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(plugin_build.load_sources(self.store), {})

    def test_existing_mimo_binds_after_initial_repository_migration(self):
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': ['qq'],
                                            'messaging_converted': True, 'repositories_bound': True})
        self.store.kv_set('mimo_audio:custom', 'saved')
        local = self.plugins / 'mimo_audio'
        local.mkdir()
        (local / '__init__.py').write_text('# bundled')
        (local / 'plugin.json').write_text('{"name":"mimo_audio"}')
        preinstalled.bootstrap(self.config, self.store)
        sources = plugin_build.load_sources(self.store)
        self.assertEqual(set(sources), {'mimo_audio'})
        self.assertEqual(sources['mimo_audio']['sha256'], 'a' * 64)
        self.assertEqual(self.store.kv_get('mimo_audio:custom'), 'saved')
        plugin_build.save_sources(self.store, {})
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(plugin_build.load_sources(self.store), {})
