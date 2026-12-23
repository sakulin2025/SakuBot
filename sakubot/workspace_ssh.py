"""Framework Shell adapter for an authenticated SSH connection lease."""
import asyncio
import base64
import ntpath
import shlex
import time
from contextlib import suppress
from pathlib import PurePosixPath


def relative_directory(cwd):
    if not isinstance(cwd, str) or '\x00' in cwd or '\n' in cwd or '\r' in cwd:
        raise ValueError('工作目录无效')
    path = cwd.replace('\\', '/')
    if path.startswith('/') or ntpath.splitdrive(path)[0] or '..' in PurePosixPath(path).parts:
        raise ValueError('cwd 应为工作空间内的相对目录')
    return PurePosixPath(path).as_posix()


def _launch(shell, root, cwd, command):
    path = root
    if cwd != '.':
        separator = '\\' if shell == 'powershell' else '/'
        path = path + ('' if path.endswith(('/', '\\')) else separator) + cwd
    if shell == 'powershell':
        def quoted(value):
            return "'" + value.replace("'", "''") + "'"

        if path == '~':
            location = '$HOME'
        elif path.startswith(('~/', '~\\')):
            location = 'Join-Path $HOME ' + quoted(path[2:])
            location = '(' + location + ')'
        else:
            location = quoted(path)
        script = (
            'try { Set-Location -LiteralPath ' + location + ' -ErrorAction Stop } '
            'catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }\n'
            '$global:LASTEXITCODE = 0\n' + command + '\n'
            'if ($?) { exit 0 }\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\nexit 1\n'
        )
        bootstrap = (
            '$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); '
            '$source = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadToEnd())); '
            '. ([ScriptBlock]::Create($source))'
        )
        encoded = base64.b64encode(bootstrap.encode('utf-16-le')).decode('ascii')
        return ('powershell.exe -NoLogo -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand ' + encoded,
                base64.b64encode(script.encode('utf-8')))
    if path == '~':
        location = '"$HOME"'
    elif path.startswith('~/'):
        location = '"$HOME"/' + shlex.quote(path[2:])
    else:
        location = shlex.quote(path if path.startswith('/') else './' + path)
    # Read the payload to EOF before eval so commands run with a closed stdin.
    wrapper = 'CDPATH= cd ' + location + ' && script=$(cat && printf .) && eval "${script%.}"'
    return '/bin/sh -c ' + shlex.quote(wrapper), command.encode('utf-8')


async def run_ssh(source, command, cwd, timeout, output, progress, observe):
    started = time.monotonic()
    shell, remote_state, exit_code = source.shell, 'not_started', None
    timed_out = False
    connected = False

    def snapshot():
        return {**output.snapshot(), 'shell': shell, 'remote_state': remote_state, 'cwd': cwd, 'exit_code': exit_code}

    try:
        async with asyncio.timeout(timeout), source.open_connection() as connection:
            connected = True
            observe(source, 'ready')
            if shell == 'auto':
                shell = await detect_shell(connection)
            observe(source, 'ready', shell=shell)
            launch, payload = _launch(shell, source.directory, cwd, command)
            remote_state = 'unknown'
            progress(snapshot())
            process = await connection.create_process(launch, input=payload, encoding=None, stderr=asyncio.subprocess.STDOUT)
            try:
                while chunk := await process.stdout.read(8192):
                    output.feed(chunk)
                    progress(snapshot())
                await process.wait_closed()
                if process.returncode is not None:
                    remote_state = 'exited'
                    exit_code = process.returncode
                else:
                    observe(source, 'unavailable')
            finally:
                if remote_state == 'unknown':
                    with suppress(Exception):
                        process.terminate()
                process.close()
                progress(snapshot())
    except TimeoutError:
        timed_out = True
        if not connected:
            observe(source, 'unavailable')
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        if not connected or remote_state == 'unknown':
            observe(source, 'unavailable')
        if isinstance(exc, ValueError):
            raise
        raise ValueError(f'SSH 执行连接失败（{type(exc).__name__}）') from None
    return {**snapshot(), 'timed_out': timed_out,
            'duration_ms': round((time.monotonic() - started) * 1000)}


async def detect_shell(connection):
    probe = await asyncio.wait_for(connection.run('cmd.exe /d /c ver', encoding='utf-8', errors='replace'), 10)
    return 'powershell' if probe.exit_status == 0 and 'windows' in probe.stdout.casefold() else 'posix'
