"""Small parent process: authenticated local restart and graceful child shutdown."""
import asyncio
import contextlib
import json
import os
import secrets
import signal
import sys
import time
import uuid
from pathlib import Path

from .boot_updates import BootUpdates, healthy


async def supervise():
    updates = BootUpdates(Path(os.environ['SAKUBOT_DATA']).resolve()) if os.getenv('SAKUBOT_IMAGE_BOOT') == '1' else None
    pending = ''
    checking = False
    secret = secrets.token_urlsafe(32)
    restart, stopping = asyncio.Event(), asyncio.Event()
    last_restart = 0.0
    restart_operation = ""

    async def receive(reader, writer):
        nonlocal last_restart, restart_operation, pending
        try:
            async with asyncio.timeout(3):
                data = json.loads(await reader.readline())
                if not isinstance(data,dict): data={}
                allowed = secrets.compare_digest(str(data.get('secret', '')), secret)
                allowed = allowed and data.get('action') == 'restart' and not stopping.is_set() and not checking and not restart.is_set()
                allowed = allowed and (not last_restart or time.monotonic() - last_restart > 30)
                if allowed:
                    last_restart = time.monotonic()
                    restart_operation = str(data.get("operation_id", ""))
                    pending = restart_operation if data.get("update") else ""
                writer.write(json.dumps({'accepted': allowed}).encode() + b'\n')
                await writer.drain()
                if allowed:
                    restart.set()
        except (ValueError, TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    server = await asyncio.start_server(receive, '127.0.0.1', 0, limit=8192)
    env = {**os.environ, 'SAKUBOT_SUPERVISOR_PORT': str(server.sockets[0].getsockname()[1]),
           'SAKUBOT_SUPERVISOR_SECRET': secret}
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stopping.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stopping.set))
    async with server:
        while not stopping.is_set():
            restart.clear()
            checking = True
            version = await asyncio.to_thread(updates.select, pending) if updates else ''
            pending = ''
            if stopping.is_set():
                break
            boot = uuid.uuid4().hex
            trial = bool(updates and updates.state.get('trial'))
            checking = trial
            worker_env = {**env, 'SAKUBOT_BOOT_ID': boot, 'SAKUBOT_RESTART_OPERATION': restart_operation}
            if updates:
                worker_env['SAKUBOT_ACTIVE_UPDATE'] = updates.active if not trial else ''
                if trial:
                    worker_env['SAKUBOT_TRIAL'] = updates.state['trial']
            child = await asyncio.create_subprocess_exec(sys.executable, '-m', 'sakubot', '--worker',
                cwd=updates.work.name if version else None, env=worker_env)
            exited = asyncio.create_task(child.wait())
            requested = asyncio.create_task(restart.wait())
            terminated = asyncio.create_task(stopping.wait())
            tasks = (exited, requested, terminated)
            if trial:
                probe = asyncio.create_task(healthy(boot, version))
                await asyncio.wait((*tasks, probe), return_when=asyncio.FIRST_COMPLETED)
                if not probe.done():
                    probe.cancel()
                result, = await asyncio.gather(probe, return_exceptions=True)
                if result is True and not exited.done() and not stopping.is_set():
                    updates.confirm()
                    checking = False
                    trial = False
            if not trial:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            should_restart = (trial or restart.is_set()) and not stopping.is_set()
            if child.returncode is None:
                if os.name == 'nt':
                    child.terminate()
                else:
                    child.send_signal(signal.SIGTERM)
                try:
                    await asyncio.wait_for(asyncio.shield(exited), 45)
                except TimeoutError:
                    child.kill()
                    await exited
            for task in (exited, requested, terminated):
                if not task.done(): task.cancel()
            await asyncio.gather(exited, requested, terminated, return_exceptions=True)
            if updates:
                updates.cleanup()
                if trial:
                    updates.rollback()
            if not should_restart:
                return child.returncode if not stopping.is_set() else 0
            print('SakuBot supervisor: restarting worker', flush=True)
    return 0
