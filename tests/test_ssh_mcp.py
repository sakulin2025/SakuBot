"""Targeted regressions for SSH MCP; no network or desktop operations."""
import asyncio
import contextlib
import json
import unittest
from tests.plugin_repositories import plugin as fixture_plugin
from types import SimpleNamespace as NS
from unittest.mock import patch

Extension = fixture_plugin('ssh_devices').Extension
PluginError = fixture_plugin('ssh_devices', 'client').PluginError
MCPSources = fixture_plugin('ssh_devices', 'mcp_sources').MCPSources
from sakubot.mcp_client import connection as module
from sakubot.mcp_client.configuration import DEFAULTS
from sakubot.mcp_client.diagnostics import Diagnostics, StderrTail
from sakubot.mcp_client.sources import plugin_source
from sakubot.plugin import ToolResultError


class ConfigurationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sources = MCPSources.__new__(MCPSources)
        self.sources.client = NS(device=lambda key: {'id': key})
        self.values = {'name': 'Cua', 'device_id': 'mac', 'command': '/Applications/CuaDriver.app/Contents/MacOS/cua-driver',
                       'args_json': '["mcp"]', 'allowed_agents': ['*'], 'tools': '*', 'call_timeout': 60}

    def test_documented_optional_fields(self):
        row = self.sources.validate(self.values)
        self.assertEqual(row['allowed_agents'], '*')
        self.assertEqual(row['call_timeout'], 60)
        row = self.sources.validate({**self.values, 'tools': ['one', 'two']})
        self.assertEqual(row['tools'], 'one\ntwo')

    def test_named_validation_errors(self):
        cases = [('call_timeout', '60', 'details.call_timeout'), ('call_timeout', True, '有限数值'),
                 ('call_timeout', float('nan'), 'details.call_timeout'), ('allowed_agents', [True], 'allowed_agents[0]'),
                 ('tools', {}, 'details.tools'), ('args_json', '[3]', 'args_json[0]'),
                 ('enabled', 'true', 'details.enabled'), ('wrong_field', 'x', 'details.wrong_field')]
        for field, value, expected in cases:
            with self.subTest(field=field, value=value), self.assertRaisesRegex(PluginError, expected.replace('[', r'\[').replace(']', r'\]')):
                self.sources.validate({**self.values, field: value})

    async def test_tool_wrapper_preserves_validation(self):
        async def invalid():
            self.sources.validate({**self.values, 'call_timeout': '60'})
        with self.assertRaisesRegex(RuntimeError, 'details.call_timeout.*str'):
            await Extension.result(None, invalid())

    def test_old_and_diagnostic_transport_factories(self):
        entry = {'id': 'one', 'name': 'One', 'revision': 'v1', 'open_transport': lambda: None}
        self.assertFalse(plugin_source(NS(id='owner'), entry).transport_diagnostics)
        entry['open_transport'] = lambda *, diagnostics=None: None
        self.assertTrue(plugin_source(NS(id='owner'), entry).transport_diagnostics)


class DiagnosticTests(unittest.TestCase):
    def test_incremental_encodings_and_partial_line(self):
        for encoding in ('utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be'):
            tail = StderrTail()
            raw = '远端错误\r\nlast line'.encode(encoding)
            for byte in raw:
                tail.feed(bytes([byte]))
            self.assertIn('last line', tail.value())
            tail.feed(b'', final=True)
            self.assertEqual(tail.value(), '远端错误\nlast line', encoding)

    def test_clixml_mixed_with_plain_text(self):
        value = ('#< CLIXML\r\n<Objs xmlns="http://schemas.microsoft.com/powershell/2004/04">'
                 '<S S="Error">running in Windows Session 0_x000D__x000A_</S></Objs>\r\nexit failed')
        tail = StderrTail()
        for byte in value.encode('utf-16'):
            tail.feed(bytes([byte]))
        tail.feed(b'', final=True)
        self.assertIn('running in Windows Session 0', tail.value())
        self.assertIn('exit failed', tail.value())
        self.assertNotIn('CLIXML', tail.value())
        self.assertNotIn('_x000', tail.value())

    def test_tail_limit_redaction_and_hint(self):
        d = Diagnostics(30, secrets=['secret-value'])
        d.feed_stderr(('\n'.join(str(i) for i in range(220)) + '\nsecret-value\n'
                       'Cua Driver requires an interactive Windows user session: running in Windows Session 0').encode(), final=True)
        self.assertEqual(len(d.stderr_tail.splitlines()), 200)
        self.assertNotIn('secret-value', d.stderr_tail)
        self.assertIn(r'mcp --socket \\.\pipe\cua-driver', d.hint)
        self.assertIn('Session 0', d.failure('failed'))


class FakeClient:
    def __init__(self, transport, gate=None, fail=False):
        self.transport, self.gate, self.fail = transport, gate, fail
        self.server_capabilities = NS(tools=NS(list_changed=False))
        self.protocol_version = 'test'

    async def __aenter__(self):
        await self.transport.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self.transport.__aexit__(*exc)

    async def list_tools(self, **kwargs):
        if self.gate:
            await self.gate.wait()
        if self.fail:
            raise RuntimeError('initialize/discovery failed')
        return NS(tools=[NS(name='desktop', description='Desktop', input_schema={'type': 'object'})], next_cursor=None)


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    def make_connection(self, transport):
        row = {**DEFAULTS, 'id': 'ssh:one', 'name': 'Cua', 'enabled': True, 'connect_timeout': 1}
        source = NS(row=row, id=row['id'], owner_id='ssh', group='mcp_one', open_transport=transport,
                    transport_diagnostics=True, owner=None)
        self.published = []
        service = NS(effective_enabled=lambda _: True, allowed=lambda *_: True,
                     publish=lambda conn, entries: self.published.append(entries), overrides={}, id='mcp',
                     runtime=NS(store=NS(log=lambda *args, **kwargs: None)))
        return module.Connection(service, source)

    async def test_catalog_and_readiness_publish_together(self):
        gate = asyncio.Event()
        @contextlib.asynccontextmanager
        async def transport(*, diagnostics):
            yield None
        connection = self.make_connection(transport)
        with patch.object(module, 'Client', lambda value, **_: FakeClient(value, gate=gate)):
            connection.task = asyncio.create_task(connection.run())
            await asyncio.sleep(.02)
            self.assertFalse(connection.ready)
            self.assertIsNone(connection.client)
            self.assertEqual(connection.catalog, [])
            self.assertEqual(connection.diagnostics.phase, 'tools_discovery')
            gate.set()
            await asyncio.wait_for(connection.attempted.wait(), 1)
            self.assertTrue(connection.ready)
            self.assertEqual(connection.status, '已连接')
            self.assertEqual(len(connection.catalog), 1)
            await connection.stop()

    async def test_failure_drains_last_stderr_before_reporting(self):
        @contextlib.asynccontextmanager
        async def transport(*, diagnostics):
            try:
                yield None
            finally:
                await asyncio.sleep(0)
                diagnostics.feed_stderr('running in Windows Session 0'.encode('utf-16'), final=True)
                diagnostics.set_exit_code(7)
        connection = self.make_connection(transport)
        with patch.object(module, 'Client', lambda value, **_: FakeClient(value, fail=True)):
            connection.task = asyncio.create_task(connection.run())
            await asyncio.wait_for(connection.attempted.wait(), 1)
            self.assertIn('Session 0', connection.error)
            self.assertIn('退出码：7', connection.error)
            self.assertFalse(connection.ready)
            self.assertEqual(connection.catalog, [])
            self.assertIsNotNone(connection.next_retry_at)
            await connection.stop()

    async def test_no_connected_zero_tools_during_cleanup(self):
        closing, release = asyncio.Event(), asyncio.Event()
        @contextlib.asynccontextmanager
        async def transport(*, diagnostics):
            try:
                yield None
            finally:
                closing.set()
                await release.wait()
        connection = self.make_connection(transport)
        with patch.object(module, 'Client', lambda value, **_: FakeClient(value)):
            connection.task = asyncio.create_task(connection.run())
            await asyncio.wait_for(connection.attempted.wait(), 1)
            connection.active = False
            connection.refresh.set()
            await asyncio.wait_for(closing.wait(), 1)
            self.assertFalse(connection.ready)
            self.assertNotEqual(connection.status, '已连接')
            release.set()
            await asyncio.wait_for(connection.task, 1)

    async def test_timeout_reports_phase_and_deadline(self):
        @contextlib.asynccontextmanager
        async def transport(*, diagnostics):
            diagnostics.set_phase('process_start')
            await asyncio.sleep(10)
            yield None
        connection = self.make_connection(transport)
        with patch.object(module, 'Client', lambda value, **_: FakeClient(value)):
            connection.task = asyncio.create_task(connection.run())
            await asyncio.wait_for(connection.attempted.wait(), 2)
            self.assertIn('超时', connection.error)
            self.assertIn('启动远端进程', connection.error)
            self.assertTrue(connection.diagnostic_state()['timed_out'])
            self.assertEqual(connection.catalog, [])
            await connection.stop()

    async def test_call_failure_keeps_live_stderr(self):
        connection = self.make_connection(None)
        connection.ready = True
        connection.catalog = [NS(name='desktop')]
        connection.diagnostics = Diagnostics(1)
        async def fail(*_, **kwargs):
            connection.diagnostics.feed_stderr(b'call stderr\r\n', final=True)
            raise RuntimeError('remote error')
        connection.client = NS(call_tool=fail)
        with self.assertRaises(ToolResultError) as error:
            await connection.call('desktop', {}, NS())
        self.assertIn('call stderr', error.exception.result['stderr_tail'])
        self.assertTrue(connection.ready)
        self.assertEqual(len(connection.rpc_tasks), 0)


if __name__ == '__main__':
    unittest.main()
