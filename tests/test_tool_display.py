import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from jsonschema import ValidationError

from sakubot.config import Config
from sakubot.mcp_client.connection import Connection
from sakubot.plugin import Invocation, Tool, ToolDisplay, object_schema, text
from sakubot.runtime import Runtime
from sakubot.store import Store


class ToolDisplayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        self.store = Store(root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(Config(), self.store)
        self.registry = self.runtime.registry
        self.registry.runtime = self.runtime
        await self.registry.enable('workspace')
        await self.registry.enable('skills')
        self.addAsyncCleanup(self.registry.stop)
        event = self.store.event('wake', 'fixture', '工具显示测试', target='main')
        self.store.execute("INSERT INTO runs(id,event_id,status) VALUES ('run',?,'running')", (event['id'],))
        self.inv = Invocation('run', 'main', call_id='test')
        self.queue = self.runtime.live.subscribe()

    def timeline_events(self):
        packets = []
        while not self.queue.empty():
            packet = self.queue.get_nowait()
            if packet['type'].startswith('tool.'):
                packets.append(packet)
        return packets

    def history(self):
        process = self.runtime.chat.snapshot()['processes'][0]
        return [item for item in process['entries'] if item['kind'] == 'tool']

    async def test_direct_match_is_visible_before_failed_execution(self):
        async def fail(inv, args):
            self.assertEqual(self.history()[0]['display']['label'], '查看 example')
            raise RuntimeError('fixture failure')

        tool = Tool('fixture_read', 'Read', object_schema({'path': text()}, ('path',)), fail,
                    plugin_id='workspace', display=ToolDisplay('查看目录', matched=lambda args, target: '查看 ' + args['path']))
        self.registry.add(tool)
        with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
            await self.registry.call('fixture_read', '{"path":"example"}', self.inv)
        started, matched, failed = self.timeline_events()
        self.assertEqual(started['display']['label'], '查看目录')
        self.assertEqual(matched['display']['label'], '查看 example')
        self.assertEqual(failed['type'], 'tool.failed')
        row = self.history()[0]
        self.assertEqual((row['name'], row['status'], row['display']['label']),
                         ('fixture_read', 'failed', '查看 example'))
        self.assertNotIn('display', tool.schema()['function'])

    async def test_workspace_shell_uses_description_as_label(self):
        args = {'command': 'exit 7', 'description': '检查构建结果', 'notify': False}
        result = await self.registry.call('workspace_shell', args, self.inv)
        self.assertEqual(result['exit_code'], 7)
        labels = [packet['display']['label'] for packet in self.timeline_events() if 'display' in packet]
        self.assertEqual(labels, ['执行 Shell 命令', '检查构建结果'])
        self.assertEqual(self.history()[0]['display']['label'], '检查构建结果')

        self.inv.call_id = 'no-description'
        with self.assertRaises(ValidationError):
            await self.registry.call('workspace_shell', {'command': 'true'}, self.inv)
        self.assertEqual(self.history()[-1]['display']['label'], '执行 Shell 命令')

    async def test_mcp_display_uses_connection_name_and_original_method(self):
        source = SimpleNamespace(id='calendar', row={'name': '日历', 'tools': '*', 'excluded_tools': []},
                                 owner=None, group='mcp_calendar')
        published = []
        service = SimpleNamespace(id='mcp', sources=lambda: {source.id: source},
                                  publish=lambda connection, entries: published.extend(entries),
                                  effective_enabled=lambda source: True, allowed=lambda source, inv: True)
        connection = Connection(service, source)
        connection.ready = True
        connection.catalog = [SimpleNamespace(name='list.events', title='远端工具标题', description='List events',
                                              input_schema=object_schema())]
        connection.call = AsyncMock(side_effect=RuntimeError('fixture failure'))
        connection.sync_tools()
        tool, = published
        self.registry.tool_sources['mcp'] = 'MCP'
        self.registry.add(tool)
        with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
            await self.registry.call(tool.name, {}, self.inv)
        connection.call.assert_awaited_once_with('list.events', {}, self.inv)
        self.assertEqual(tool.description, '[日历] List events')
        row = self.history()[0]
        self.assertEqual(row['name'], 'mcp__server__list_events')
        self.assertEqual(row['display'], {'label': 'MCP: 调用 日历 连接的 list.events 方法', 'icon': 'connection'})
        self.assertEqual(row['status'], 'failed')

    async def test_script_skill_label_overrides_the_function_id(self):
        directory = self.runtime.skills.root / 'report'
        scripts = directory / 'scripts'
        scripts.mkdir(parents=True)
        (directory / 'SKILL.md').write_text(
            '---\nname: 测试报告\ndescription: 测试脚本技能显示\nfunctions:\n'
            '  report:\n    path: scripts/report.py\n    label: 汇总测试报告\n---\n')
        (scripts / 'report.py').write_text('def report():\n    raise RuntimeError("fixture failure")\n')
        with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
            await self.registry.call('skill_tool', {'skill': 'local.report', 'func': 'report'}, self.inv)
        labels = [packet['display']['label'] for packet in self.timeline_events() if 'display' in packet]
        self.assertEqual(labels, ['调用技能函数', '汇总测试报告'])
        self.assertEqual(self.history()[0]['display']['label'], '汇总测试报告')

    async def test_unmatched_target_retains_default_and_native_target_resolves(self):
        with self.assertRaisesRegex(ValueError, '工作空间不存在'):
            await self.registry.call('workspace_switch', {'workspace_id': 'missing'}, self.inv)
        self.assertEqual([packet['type'] for packet in self.timeline_events()], ['tool.started', 'tool.failed'])
        self.assertEqual(self.history()[0]['display']['label'], '切换工作空间')

        self.inv.call_id = 'native'
        await self.registry.call('skill_tool', {'skill': 'workspace.files', 'func': 'workspace_switch',
                                                'args': {'workspace_id': 'local'}}, self.inv)
        labels = [packet['display']['label'] for packet in self.timeline_events() if 'display' in packet]
        self.assertEqual(labels, ['调用技能函数', '切换工作空间', '将工作空间切换到「本地容器」'])
        self.assertEqual(self.history()[-1]['resolution']['target']['id'], 'local')

    async def test_bad_arguments_and_formatter_failure_are_independent(self):
        def formatter(args, target):
            raise RuntimeError('formatting only')

        async def read(inv, args):
            return args

        self.registry.add(Tool('fixture_read', 'Read', object_schema({'path': text()}, ('path',)), read,
                               plugin_id='workspace', display=ToolDisplay('查看目录', matched=formatter)))
        with self.assertRaises(ValidationError):
            await self.registry.call('fixture_read', {}, self.inv)
        self.assertEqual(self.history()[-1]['display']['label'], '查看目录')
        self.inv.call_id = 'works'
        self.assertEqual(await self.registry.call('fixture_read', {'path': '.'}, self.inv), {'path': '.'})
        self.assertEqual(self.history()[-1]['display']['label'], '查看目录')

    def test_old_output_is_not_used_to_reconstruct_presentation(self):
        self.store.execute("""INSERT INTO tool_calls(run_id,call_id,tool_name,plugin_id,origin,arguments,output,status,started)
                             VALUES ('run','old','skill_read','skills','agent','{}',?,'done',1)""",
                           (json.dumps({'id': 'old.example', 'name': 'Legacy'}),))
        entry = self.history()[0]
        self.assertEqual(entry['name'], 'skill_read')
        self.assertEqual(entry['display'], {})
        self.assertEqual(entry['resolution'], {})
