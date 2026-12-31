import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sakubot.config import Config, Settings
from sakubot.components import RETIRED, system_ids
from sakubot.control.configuration import Configuration
from sakubot.conversation import Conversation
from sakubot.plugin import Registry
from sakubot.store import Store
from sakubot.system.arrangements.service import Arrangements
from sakubot.system.memory import Extension as Memory
from sakubot.system.web.search_settings import SearchSettings
from sakubot.wake_prompt import LEGACY_AFFECT_DEFAULT, render, validate_environment_template


class SettingsMigrationTests(unittest.IsolatedAsyncioTestCase):
    def test_progress_reminder_defaults_and_explicit_overrides(self):
        defaults = Settings().progress_reminder
        self.assertTrue(defaults.enabled)
        self.assertEqual((defaults.tool_threshold, defaults.seconds_threshold, defaults.mode), (10, 60, 'remind'))
        saved = Settings(progress_reminder={'enabled': False, 'tool_threshold': 5, 'seconds_threshold': 30})
        self.assertFalse(saved.progress_reminder.enabled)
        self.assertEqual((saved.progress_reminder.tool_threshold, saved.progress_reminder.seconds_threshold), (5, 30))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, SAKUBOT_DATA=directory.name)
        env.start()
        self.addCleanup(env.stop)
        root = Path(directory.name)
        self.config_path = root / 'config.json'
        self.config_path.write_text(json.dumps({
            'max_steps': 29,
            'conversation': {'tool_events': True, 'ignore_similar_messages': True},
            'providers': [{'id': 'provider', 'name': 'Provider', 'api_base': 'https://example.test'}],
            'models': [
                {'id': identifier, 'provider_id': 'provider', 'model_id': identifier,
                 'capabilities': {'embedding': True}, 'embedding_dimensions': 3}
                for identifier in ('old-model', 'new-model')
            ],
        }))
        self.config = Config()
        self.store = Store(root)
        self.addCleanup(self.store.db.close)
        self.web_file = root / 'plugin_data' / 'web' / 'config.json'
        self.web_file.parent.mkdir()
        self.old_web = {'provider': 'searxng', 'base_url': 'https://search.example.test', 'api_key': 'old-search-key'}
        self.web_file.write_text(json.dumps(self.old_web))
        self.old_memory = {'provider_id': 'provider', 'embedding_model': 'old-model',
                           'auto_memory': False, 'auto_recall': True, 'recall_limit': 9, 'min_score': 0.45}
        self.store.kv_set('memory:settings', self.old_memory)
        self.store.kv_set('conversation.source_trust', {'chat.trusted': True, 'chat.untrusted': False})
        self.config.migrate_builtin_settings(self.store)
        self.runtime = SimpleNamespace(config=self.config, store=self.store, model=SimpleNamespace(), live=Mock(), registry=SimpleNamespace())
        self.runtime.control = SimpleNamespace(runtime=self.runtime, lock=asyncio.Lock())
        self.runtime.control.configuration = Configuration(self.runtime.control)

    def test_upgrade_preserves_old_values_and_hides_credentials(self):
        raw = json.loads(self.config_path.read_text())
        self.assertEqual(raw['max_steps'], 29)
        self.assertEqual(raw['memory']['recall_limit'], 9)
        self.assertFalse(raw['memory']['auto_memory'])
        self.assertEqual(self.config.settings.memory_model_id(), 'old-model')
        self.assertEqual(raw['web_search']['searxng_url'], self.old_web['base_url'])
        self.assertEqual(raw['web_search']['searxng_api_key'], self.old_web['api_key'])
        self.assertEqual(raw['conversation_source_trust'], {'chat.trusted': True, 'chat.untrusted': False})
        self.assertTrue(self.config.settings.conversation.ignore_similar_messages)
        self.assertFalse(hasattr(self.config.settings.conversation, 'tool_events'))
        self.assertNotIn('old-search-key', json.dumps(self.config.public()))
        self.assertEqual(json.loads(self.web_file.read_text()), self.old_web)
        self.assertEqual(self.store.kv_get('memory:settings'), self.old_memory)

    async def test_retired_plugins_stay_inactive_with_existing_data(self):
        root = self.config_path.parent
        raw = json.loads(self.config_path.read_text())
        raw['plugins'] = [*sorted(RETIRED), 'qq']
        raw['agent_settings'] = {'virtual_life:legacy': {}, 'team:member': {}, 'qq:judge': {}}
        self.config_path.write_text(json.dumps(raw))
        for name in RETIRED:
            program = root / 'plugins' / name
            program.mkdir()
            (program / '__init__.py').write_text("raise AssertionError('retired plugin imported')\n")
            self.store.event('wake', name, '旧唤醒', uid=name)
        self.store.event('wake', 'qq', 'QQ 消息', uid='qq')
        self.store.kv_set('team:members', [{'name': '历史成员'}])

        restored = Config()
        self.assertEqual(restored.settings.plugins, ['qq'])
        self.assertEqual(list(restored.settings.agent_settings), ['qq:judge'])
        self.assertTrue(RETIRED.isdisjoint(system_ids()))
        registry = Registry()
        registry.runtime = SimpleNamespace(config=restored, store=self.store)
        self.assertTrue(RETIRED.isdisjoint(row['name'] for row in registry.installed_catalog()))
        with self.assertRaisesRegex(ValueError, '插件功能已移除'):
            await registry.enable('virtual_life')

        reopened = Store(root)
        self.addCleanup(reopened.db.close)
        statuses = {row['uid']: row['status'] for row in reopened.rows('SELECT uid,status FROM events')}
        self.assertEqual(statuses, {**dict.fromkeys(RETIRED, 'cancelled'), 'qq': 'pending'})
        self.assertEqual(reopened.kv_get('team:members'), [{'name': '历史成员'}])

    def test_saved_wake_templates_render_retired_affect_field_as_empty(self):
        self.assertEqual(validate_environment_template(LEGACY_AFFECT_DEFAULT), '')
        template = '来源 {{ source.name }}{% if affect.summary %}：{{ affect.summary }}{% endif %}'
        self.assertEqual(validate_environment_template(template), template)
        self.assertEqual(render(template, {'source': {'name': '网页'}}), '来源 网页')

    async def test_managed_writes_survive_restart_without_reimport(self):
        search = SearchSettings()
        search.runtime = self.runtime
        await search.save_search_config(SimpleNamespace(json=AsyncMock(return_value={
            'provider': 'tavily', 'api_key': 'new-search-key',
        })))
        conversation = Conversation(self.runtime)
        conversation.declare('chat', 'trusted', 'trusted', {'tool': lambda packet: None}, fallback=True)
        conversation.declare('chat', 'fresh', 'fresh', {'tool': lambda packet: None})
        self.assertFalse(conversation.syncs_tool_events('chat.fresh'))
        self.assertTrue(conversation.is_fallback('chat.trusted'))
        self.assertFalse(conversation.is_fallback('chat.fresh'))
        async with self.runtime.control.lock:
            conversation.set_trust('chat.trusted', False)
            conversation.set_tool_events('chat.trusted', True)
            conversation.set_fallback('chat.trusted', False)
            with self.assertRaises(ValueError):
                conversation.set_tool_events('chat.fresh', 'yes')
            with self.assertRaises(ValueError):
                conversation.set_fallback('chat.fresh', 'yes')
        self.assertTrue(conversation.syncs_tool_events('chat.trusted'))
        self.assertFalse(conversation.syncs_tool_events('chat.fresh'))
        self.assertFalse(conversation.is_fallback('chat.trusted'))
        memory = Memory(self.runtime)
        memory.api = Mock()
        memory.skill_handler = Mock()
        memory.setup()
        memory.schedule_index = Mock()
        signature = memory.route()[2]
        self.store.execute('INSERT INTO memories VALUES (?, ?, ?, ?)', ('test', 'text', 'test', 0))
        self.store.execute('INSERT INTO memory_vectors VALUES (?, ?, ?, ?)', ('test', signature, 'hash', '[1,0,0]'))
        await memory.set_settings(SimpleNamespace(json=AsyncMock(return_value={'recall_limit': 11})))
        memory.schedule_index.assert_not_called()
        await memory.set_settings(SimpleNamespace(json=AsyncMock(return_value={'model_id': 'new-model', 'reuse_vectors': True})))
        memory.schedule_index.assert_called_once()
        restored = Config()
        restored.migrate_builtin_settings(self.store)
        self.runtime.config = restored
        self.assertEqual(restored.settings.web_search.api_key, 'new-search-key')
        self.assertFalse(conversation.is_trusted('chat.trusted'))
        self.assertTrue(restored.settings.conversation_source_tool_events == {'chat.trusted': True})
        self.assertNotIn('conversation_source_tool_events', restored.public())
        self.assertEqual(restored.settings.conversation_source_fallback, {'chat.trusted': False})
        self.assertNotIn('conversation_source_fallback', restored.public())
        self.assertFalse(conversation.is_fallback('chat.trusted'))
        self.assertEqual(restored.settings.memory.recall_limit, 11)
        self.assertEqual(memory.route()[1].id, 'new-model')
        self.assertEqual(memory.route()[2], signature)
        self.assertEqual((await memory.get_settings(None))['indexed'], 1)
        self.assertEqual(self.store.kv_get('memory:settings'), self.old_memory)
        with self.assertRaises(ValueError):
            await self.runtime.control.configuration.patch({'conversation_source_trust': {'chat.trusted': True}})
        with self.assertRaises(ValueError):
            await self.runtime.control.configuration.patch({'conversation_source_tool_events': {'chat.fresh': True}})
        with self.assertRaises(ValueError):
            await self.runtime.control.configuration.patch({'conversation_source_fallback': {'chat.fresh': True}})

    def test_arrangement_migration_preserves_existing_clock_and_recovers_a_pending_reset(self):
        self.store.db.execute('''CREATE TABLE arrangement_settings (
            id INTEGER PRIMARY KEY, data TEXT NOT NULL, version INTEGER NOT NULL,
            next_at REAL, last_result TEXT NOT NULL DEFAULT '{}')''')
        old = {'enabled': True, 'start_time': '08:30', 'end_time': '21:00', 'timezone': 'Asia/Shanghai',
               'interval_minutes': 45, 'jitter_minutes': 5, 'condition_mode': 'any',
               'state_conditions': [{'state_id': 'sample.activity', 'operator': 'ne', 'value': 'busy'}]}
        last_round = {'reason': 'triggered', 'round_id': 'existing-round'}
        self.store.execute('INSERT INTO arrangement_settings VALUES(1,?,?,?,?)',
                           (json.dumps(old), 7, 1200, json.dumps(last_round)))
        config = json.loads(self.config_path.read_text())
        config.pop('timezone')
        self.config_path.write_text(json.dumps(config))
        self.runtime.config = Config()
        plugin = SimpleNamespace(runtime=self.runtime)
        service = Arrangements(plugin)
        self.assertEqual(service.config(), {'id': 1, 'data': old, 'version': 7, 'next_at': 1200,
                                            'last_result': last_round})
        persisted = json.loads(self.config_path.read_text())
        self.assertEqual(persisted['timezone'], old['timezone'])
        self.assertEqual(persisted['arrangement_schedule']['data'], {k: v for k, v in old.items() if k != 'timezone'})

        unchanged_clock = service.configure({'start_time': '10:00'}, 7)
        self.assertEqual(unchanged_clock['version'], 8)
        self.assertEqual(unchanged_clock['next_at'], 1200)
        with self.assertRaises(RuntimeError):
            service.configure({'enabled': False}, 7)

        with patch.object(service, 'next_time', return_value=3500), patch.object(self.store, 'execute', side_effect=OSError):
            with self.assertRaises(OSError):
                service.configure({'interval_minutes': 40}, 8)
        self.runtime.config = Config()
        restored = Arrangements(plugin)
        self.assertEqual(restored.config()['next_at'], 3500)
        self.assertEqual(restored.config()['version'], 9)
        self.assertEqual(restored.config()['last_result'], last_round)
        self.assertEqual(restored.config()['data'], {**old, 'start_time': '10:00', 'interval_minutes': 40})
        self.store.execute('UPDATE arrangement_settings SET next_at=7000 WHERE id=1')
        self.assertEqual(Arrangements(plugin).config()['next_at'], 7000)
        self.assertEqual(json.loads(self.store.one('SELECT data FROM arrangement_settings')['data']), old)
