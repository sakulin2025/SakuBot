import asyncio
import base64
import os
import shutil
import tempfile
import unittest
from tests.plugin_repositories import repository
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import asyncssh

from sakubot.config import Config
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store
from sakubot.workspace_ssh import _launch


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(self.root)))
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(Config(), self.store)
        self.runtime.registry.runtime = self.runtime
        extension_dir = repository('ssh_devices')
        shutil.copytree(extension_dir, self.root / 'plugins' / 'ssh_devices',
                        ignore=shutil.ignore_patterns('__pycache__', 'web'))
        await self.runtime.registry.enable('workspace')
        await self.runtime.registry.enable('ssh_devices')
        self.addAsyncCleanup(self.runtime.registry.stop)
        self.invocation = Invocation('workspace-test', 'main')

    async def call(self, name, invocation=None, **args):
        invocation = invocation or self.invocation
        invocation.call_id = uuid.uuid4().hex
        return await self.runtime.registry.call(name, args, invocation)

    async def add_device(self, port=22):
        result = await self.call('ssh_device', action='add', details={
            'name': 'Test SSH', 'description': 'Isolated fixture', 'address': '127.0.0.1',
            'username': 'fixture', 'port': port,
        })
        return 'ssh_devices:' + result['device']['id']

    async def test_catalog_visibility_and_revision(self):
        catalog = self.runtime.workspaces
        self.assertEqual([row['id'] for row in (await self.call('workspace_list_sources'))['items']], ['local'])
        key = await self.add_device()
        item = (await self.call('workspace_list_sources'))['items'][1]
        self.assertEqual(item['id'], key)
        self.assertEqual(item['status'], 'unchecked')
        self.assertNotIn('address', item)

        await self.call('workspace_switch', workspace_id=key)
        other = Invocation('other-run', 'main')
        self.assertEqual((await self.call('workspace_list_sources', other))['current']['id'], 'local')

        device_id = key.split(':')[1]
        await self.call('ssh_device', action='update', device=device_id, details={'name': 'Renamed'})
        self.assertEqual(catalog.effective(self.invocation).name, 'Renamed')
        await self.call('ssh_device', action='update', device=device_id, details={'port': 2222})
        with self.assertRaisesRegex(ValueError, '配置已更新'):
            catalog.effective(self.invocation)

        with patch.object(self.runtime.agents, 'visible_plugins', return_value=[]):
            self.assertEqual([row['id'] for row in (await self.call('workspace_list_sources'))['items']], ['local'])
            with self.assertRaisesRegex(ValueError, '无法使用'):
                await self.call('workspace_shell', command='true', description='Check', workspace_id=key)
        self.runtime.current_run = {'id': self.invocation.run_id, 'wake_source': 'original'}
        self.addCleanup(setattr, self.runtime, 'current_run', None)
        await self.call('workspace_switch', workspace_id=key)
        self.runtime.current_run['wake_source'] = 'other'
        with self.assertRaisesRegex(ValueError, '来源已变化'):
            catalog.effective(self.invocation)

    async def test_cancel_and_revoke_remote_job_after_switching(self):
        process_started = asyncio.Event()
        connection_closed = asyncio.Event()

        @asynccontextmanager
        async def connection():
            stream = asyncio.StreamReader()
            process = SimpleNamespace(stdout=stream, terminate=lambda: None, close=lambda: None)

            async def launch(*args, **kwargs):
                process_started.set()
                return process

            try:
                yield SimpleNamespace(create_process=launch)
            finally:
                connection_closed.set()

        self.runtime.workspaces.replace('ssh_devices', [{
            'id': 'fixture', 'name': 'Mock', 'kind': 'ssh', 'shell': 'posix', 'open_connection': connection,
        }])
        await self.call('workspace_switch', workspace_id='ssh_devices:fixture')
        job = await self.call('workspace_shell', command='true', description='Mock fixture', wait_seconds=0, notify=False)
        await asyncio.wait_for(process_started.wait(), 2)
        await self.call('workspace_switch', workspace_id='local')
        stopped = await self.call('workspace_shell_stop', id=job['id'])
        self.assertEqual(stopped['workspace_id'], 'ssh_devices:fixture')
        self.assertEqual(stopped['status'], 'cancelled')
        self.assertEqual(stopped['remote_state'], 'unknown')
        self.assertTrue(connection_closed.is_set())

        process_started.clear()
        connection_closed.clear()
        job = await self.call('workspace_shell', command='true', description='Mock fixture', wait_seconds=0,
                              notify=False, workspace_id='ssh_devices:fixture')
        await asyncio.wait_for(process_started.wait(), 2)
        await self.runtime.registry.disable('ssh_devices')
        stopped = await self.runtime.workspace.shell_runner.job(job['id'])
        self.assertEqual(stopped['status'], 'cancelled')
        self.assertTrue(connection_closed.is_set())
        self.assertIsNone(self.runtime.workspaces.sources.get('ssh_devices:fixture'))

    async def test_shell_and_sftp_with_same_workspace_id(self):
        remote_home = self.root / 'remote home'
        remote_home.mkdir()
        (remote_home / "sub'dir").mkdir()

        async def process_handler(process):
            if process.command == 'cmd.exe /d /c ver':
                process.exit(127)
                return
            data = await process.stdin.read()
            child = await asyncio.create_subprocess_shell(process.command, cwd=remote_home,
                env={**os.environ, 'HOME': str(remote_home)}, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            output, errors = await child.communicate(data)
            process.stdout.write(output)
            process.stderr.write(errors)
            process.exit(child.returncode)

        class Server(asyncssh.SSHServer):
            def begin_auth(self, username):
                return False

        server = await asyncssh.listen('127.0.0.1', 0, server_factory=Server,
                                       server_host_keys=[asyncssh.generate_private_key('ssh-ed25519')],
                                       process_factory=process_handler, encoding=None,
                                       sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=os.fsencode(remote_home)))
        try:
            key = await self.add_device(server.get_port())
            await self.call('workspace_switch', workspace_id=key)
            result = await self.call('workspace_shell', cwd="sub'dir", notify=False,
                                     command="printf '远端\u001f'; pwd; printf err >&2; exit 7", description='Execute fixture')
            self.assertEqual(result['workspace_id'], key)
            self.assertEqual(result['exit_code'], 7)
            self.assertEqual(result['remote_state'], 'exited')
            self.assertEqual(result['shell'], 'posix')
            self.assertIn(str(remote_home / "sub'dir"), result['output'])
            self.assertIn('远端\u001f', result['output'])
            self.assertIn('err', result['output'])
            local = await self.call('workspace_shell', command='pwd', description='Check local directory',
                                    workspace_id='local', notify=False)
            self.assertEqual(local['output'].strip(), str(self.runtime.workspace.root))
            self.assertEqual((await self.call('workspace_list_sources'))['current']['id'], key)
            (self.runtime.workspace.root / 'upload.txt').write_bytes(b'fixture')
            started = await self.call('ssh_file', workspace_id=key, action='upload', path='/fixture.txt',
                                      local_path='upload.txt', wait_seconds=0)
            done = await self.call('ssh_file', workspace_id=key, action='transfer_status',
                                   transfer_id=started['transfer_id'], wait_seconds=5)
            self.assertEqual(done['status'], 'completed', done)
            self.assertEqual((remote_home / 'fixture.txt').read_bytes(), b'fixture')
            downloaded = await self.call('ssh_file', workspace_id=key, action='download', path='/fixture.txt')
            self.assertEqual(downloaded['status'], 'completed', downloaded)
            self.assertEqual(self.runtime.workspace.path(downloaded['workspace_path']).read_bytes(), b'fixture')
            self.assertTrue(downloaded['artifact']['url'])
        finally:
            server.close()
            await server.wait_closed()

    def test_windows_command_payload(self):
        launch, payload = _launch('powershell', 'C:\\', '.', "Write-Output '中文'")
        self.assertTrue(launch.startswith('powershell.exe '))
        script = base64.b64decode(payload).decode()
        self.assertIn("Set-Location -LiteralPath 'C:\\'", script)
        self.assertIn("Write-Output '中文'", script)
