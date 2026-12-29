import json
import os
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from sakubot.config import Config, Settings
from sakubot.control.configuration import Configuration
from sakubot.plugin import Registry
from sakubot.plugin_settings import save


class PluginLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_config_rollback_recovers_plugin_removed_before_stop_fails(self):
        previous = Settings(plugins=['old_extension'])
        loaded = {'old_extension'}

        async def enable(name, *, start):
            loaded.add(name)

        async def disable(name):
            loaded.remove(name)
            if name == 'old_extension':
                raise RuntimeError('stop failed')

        config = SimpleNamespace(settings=previous, managed_models={}, managed_owners={})
        config.save = Mock(side_effect=lambda settings: setattr(config, 'settings', settings))
        registry = SimpleNamespace(loaded=loaded.__contains__, enable=AsyncMock(side_effect=enable),
                                   disable=AsyncMock(side_effect=disable))
        runtime = SimpleNamespace(registry=registry, config=config, model=SimpleNamespace(settings=previous),
                                  personas=SimpleNamespace(get=Mock()), sources_started=True)
        control = SimpleNamespace(runtime=runtime, plugins=SimpleNamespace(idle=AsyncMock()))
        with self.assertRaisesRegex(RuntimeError, 'stop failed'):
            await Configuration(control)._apply({**previous.model_dump(), 'plugins': ['new_extension']})
        self.assertEqual(loaded, {'old_extension'})
        self.assertIs(runtime.config.settings, previous)
        self.assertIs(runtime.model.settings, previous)
        registry.enable.assert_any_await('old_extension', start=True)
        registry.disable.assert_any_await('new_extension')

    async def test_single_file_reload_reads_same_size_source_changed_at_same_time(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'plugins').mkdir()
            source = root / 'plugins' / 'reload_sample.py'
            prefix = 'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    version = '
            source.write_text(prefix + '1\n')
            timestamp = source.stat().st_mtime_ns
            py_compile.compile(source, doraise=True)
            registry = Registry()
            registry.runtime = SimpleNamespace(config=SimpleNamespace(root=root), agents=SimpleNamespace(instances={}),
                                               mcp=Mock(wait_owner_closed=AsyncMock()),
                                               workspaces=Mock(wait_owner_closed=AsyncMock()),
                                               sources_started=True, store=SimpleNamespace(log=Mock()))
            registry.remove_entries = Mock()
            module = 'sakubot_extension_reload_sample'
            from sakubot.plugin_dependencies import paths
            self.addCleanup(sys.modules.pop, module, None)
            for path in paths(root):
                self.addCleanup(lambda p=path: sys.path.remove(p) if p in sys.path else None)
            await registry.enable('reload_sample')
            self.assertEqual(registry.plugins[0].version, 1)
            source.write_text(prefix + '2\n')
            os.utime(source, ns=(timestamp, timestamp))
            await registry.reload('reload_sample')
            self.assertEqual(registry.plugins[0].version, 2)


class PluginSettingsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        package = self.root / 'plugins' / 'settings_sample'
        package.mkdir(parents=True)
        (package / '__init__.py').touch()
        self.fields = [{'key': 'title', 'label': 'Title', 'type': 'string', 'default': 'old'}]
        (package / 'plugin.json').write_text(json.dumps({'settings': {'fields': self.fields}}))
        self.path = self.root / 'plugin_data' / 'settings_sample' / 'config.json'
        self.registry = SimpleNamespace(plugins=[], revision='original')
        self.runtime = SimpleNamespace(registry=self.registry, config=SimpleNamespace(root=self.root, atomic=Config.atomic),
                                       store=SimpleNamespace(log=Mock()))

    async def test_first_save_for_disabled_plugin_creates_config_directory(self):
        result = await save(self.runtime, 'settings_sample', {'title': 'new'})
        self.assertEqual(result['values']['title'], 'new')
        self.assertEqual(json.loads(self.path.read_text()), {'title': 'new'})

    async def test_failed_callback_restores_file_and_live_config(self):
        self.path.parent.mkdir(parents=True)
        existing = '{"title":"old"}\n'
        self.path.write_text(existing)
        config = {'title': 'old'}
        seen = []

        async def apply():
            title = config['title']
            seen.append(title)
            self.assertEqual(json.loads(self.path.read_text())['title'], title)
            if title == 'new':
                raise ValueError('activation failed')

        self.registry.plugins.append(SimpleNamespace(id='settings_sample', _configuration=config,
                                                     _settings_form={'fields': self.fields, 'on_saved': apply}))
        with self.assertRaisesRegex(RuntimeError, '已恢复旧设置'):
            await save(self.runtime, 'settings_sample', {'title': 'new'})
        self.assertEqual(seen, ['new', 'old'])
        self.assertEqual(config, {'title': 'old'})
        self.assertEqual(self.path.read_text(), existing)
