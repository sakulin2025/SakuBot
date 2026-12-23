"""Authenticated SSH leases and independent MCP process/tunnel channels."""
import asyncio
import base64
import contextlib
import json
import shlex
import subprocess
from dataclasses import dataclass, field

import anyio
import asyncssh
from sakubot.mcp_client import stdio_transport
from sakubot.workspace_ssh import detect_shell

from .client import PluginError
from .mcp_http import http_transport


@dataclass
class Lease:
    lock: object = field(default_factory=asyncio.Lock)
    ssh: object = None
    signature: str = ''
    platform: str = ''
    users: int = 0


async def close_ssh(ssh):
    if ssh:
        ssh.close()
        with anyio.move_on_after(5, shield=True):
            with contextlib.suppress(asyncssh.Error, OSError):
                await ssh.wait_closed()


class Pool:
    def __init__(self, client):
        self.client = client
        self.entries = {}
        self.closed = False

    @contextlib.asynccontextmanager
    async def lease(self, device_id):
        if self.closed:
            raise PluginError('SSH MCP 连接池已关闭')
        entry = self.entries.setdefault(device_id, Lease())
        async with entry.lock:
            if self.closed:
                raise PluginError('SSH MCP 连接池已关闭')
            if entry.ssh is None or entry.ssh.is_closed():
                entry.ssh, entry.signature = await self.client.open_device(device_id)
                entry.platform = ''
            entry.users += 1
        try:
            yield entry
        finally:
            with anyio.CancelScope(shield=True):
                async with entry.lock:
                    entry.users -= 1
                    if entry.users == 0:
                        ssh, entry.ssh = entry.ssh, None
                        await close_ssh(ssh)

    async def close(self):
        self.closed = True
        for entry in list(self.entries.values()):
            async with entry.lock:
                ssh, entry.ssh = entry.ssh, None
                await close_ssh(ssh)
        self.entries.clear()


def ps_string(value):
    return "'" + value.replace("'", "''") + "'"


def launch_command(record, platform):
    command, args = record['command'], json.loads(record['args_json'])
    env = json.loads(record['env_json'])
    if platform != 'windows':
        invocation = shlex.join(['env', *(key + '=' + value for key, value in env.items()), command, *args])
        return ('cd ' + shlex.quote(record['cwd']) + ' && ' if record['cwd'] else '') + 'exec ' + invocation
    # Binary stream forwarding avoids PowerShell's text pipeline and encoding conversions.
    bridge = r'''
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading.Tasks;
public static class SakuMcpBridge {
    public static int Run(string exe, string args, string cwd, IDictionary<string,string> env) {
        var info = new ProcessStartInfo(exe, args);
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardInput = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        if (!String.IsNullOrEmpty(cwd)) info.WorkingDirectory = cwd;
        foreach (var item in env) info.EnvironmentVariables[item.Key] = item.Value;
        using (var proc = Process.Start(info)) {
            try {
                Task.Run(async () => {
                    try { await Console.OpenStandardInput().CopyToAsync(proc.StandardInput.BaseStream); }
                    catch (Exception) { }
                    finally { try { proc.StandardInput.Close(); } catch (System.InvalidOperationException) { } }
                });
                var output = proc.StandardOutput.BaseStream.CopyToAsync(Console.OpenStandardOutput());
                var error = proc.StandardError.BaseStream.CopyToAsync(Console.OpenStandardError());
                proc.WaitForExit();
                Task.WaitAll(output, error);
                return proc.ExitCode;
            } finally { if (!proc.HasExited) proc.Kill(); }
        }
    }
}
'''
    script = "$ErrorActionPreference='Stop'; Add-Type -WarningAction SilentlyContinue -TypeDefinition @'\n" + bridge + "\n'@;\n"
    script += "$vars = New-Object 'System.Collections.Generic.Dictionary[string,string]';\n"
    for key, value in env.items():
        script += '$vars.Add(' + ps_string(key) + ',' + ps_string(value) + ');\n'
    if record['cwd']:
        script += 'Set-Location -LiteralPath ' + ps_string(record['cwd']) + ' -ErrorAction Stop;\n'
    script += "foreach ($key in $vars.Keys) { if ($key -ieq 'PATH') { $env:PATH=$vars[$key] } };\n"
    script += '$exe=(Get-Command -Name ' + ps_string(command) + ' -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source;\n'
    script += "if ($exe -notmatch '(?i)\\.(exe|com)$') { throw 'Use an executable interpreter (node.exe/python.exe/cmd.exe) and put the script in args.' };\n"
    script += 'exit ([SakuMcpBridge]::Run($exe,' + ps_string(subprocess.list2cmdline(args)) + ',' + ps_string(record['cwd']) + ',$vars));'
    return 'powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand ' + base64.b64encode(script.encode('utf-16-le')).decode('ascii')


async def close_process(process):
    with anyio.CancelScope(shield=True):
        with contextlib.suppress(asyncssh.Error, OSError):
            process.stdin.write_eof()
        with anyio.move_on_after(2):
            await process.wait_closed()
        if process.exit_status is None:
            with contextlib.suppress(asyncssh.Error, OSError):
                process.terminate()
            with anyio.move_on_after(2):
                await process.wait_closed()
        if process.exit_status is None:
            with contextlib.suppress(asyncssh.Error, OSError):
                process.kill()
        process.close()
        with anyio.move_on_after(2):
            with contextlib.suppress(asyncssh.Error, OSError):
                await process.wait_closed()


@contextlib.asynccontextmanager
async def transport(pool, record, *, diagnostics=None):
    def phase(name):
        if diagnostics:
            diagnostics.set_phase(name)

    if diagnostics:
        diagnostics.add_secrets([*json.loads(record['env_json']).values(), *json.loads(record['headers_json']).values()])
    phase('ssh_connect')
    async with pool.lease(record['device_id']) as lease:
        if record['mode'] == 'streamable-http':
            async with http_transport(lease.ssh, record, diagnostics) as streams:
                yield streams
            return
        async with lease.lock:
            platform = record['platform']
            if platform == 'auto':
                phase('platform_detect')
                if not lease.platform:
                    shell = await detect_shell(lease.ssh)
                    lease.platform = 'windows' if shell == 'powershell' else 'posix'
                platform = lease.platform
            command = launch_command(record, platform)
        phase('process_start')
        process = await lease.ssh.create_process(command, encoding=None, request_pty=False)

        async def read():
            return await process.stdout.read(65536)

        async def write(data):
            process.stdin.write(data)
            await process.stdin.drain()

        async def drain_stderr():
            try:
                while data := await process.stderr.read(65536):
                    if diagnostics:
                        diagnostics.feed_stderr(data)
            finally:
                if diagnostics:
                    diagnostics.feed_stderr(b'', final=True)

        stderr = asyncio.create_task(drain_stderr())
        try:
            phase('mcp_initialize')
            async with stdio_transport(read, write) as streams:
                yield streams
        finally:
            if diagnostics and not diagnostics.failure_phase:
                diagnostics.failure_phase = diagnostics.phase
            await close_process(process)
            # Drain the last pipe bytes before publishing a connection failure.
            with anyio.move_on_after(1, shield=True):
                await asyncio.shield(stderr)
            if not stderr.done():
                stderr.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(stderr, return_exceptions=True)
            if diagnostics:
                diagnostics.set_exit_code(process.exit_status if process.exit_status is not None else process.exit_signal)
