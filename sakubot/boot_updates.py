"""Image-owned worker selection. Only touch SQLite while the worker is stopped."""
import asyncio
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import httpx
from packaging.version import Version

from . import __version__
from .data_version import guard
from .overlay import unpack


class BootUpdates:
    def __init__(self, data):
        self.root = data / 'updates'
        self.db = data / 'sakubot.sqlite3'
        self.snapshot = self.root / 'before.sqlite3'
        self.path = self.root / 'state.json'
        self.work = None
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.active = ''
        for key in ('current', 'previous', 'trial'):
            if self.state.get(key) and not re.fullmatch('[a-f0-9]{32}', self.state[key]):
                raise ValueError('无效的更新记录')


    def save(self, **changes):
        value = {**self.state, **changes}
        tmp = self.path.with_suffix('.tmp')
        with tmp.open('w') as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream)
        tmp.replace(self.path)
        self.state = value
        fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def rollback(self):
        trial = self.state['trial']
        if self.snapshot.exists():
            for suffix in ('-wal', '-shm', '-journal'):
                Path(str(self.db) + suffix).unlink(missing_ok=True)
            self.snapshot.replace(self.db)
        self.save(trial='', failed=trial)
        print('SakuBot: update rolled back', flush=True)

    def prepare(self, operation):
        if not re.fullmatch('[a-f0-9]{32}', operation):
            raise ValueError('更新任务无效')
        candidate = self.load(operation)
        guard(self.root.parent, candidate)
        current = self.active
        if current:
            old = json.loads((self.root / current / 'manifest.json').read_text())
            if Version(candidate) <= Version(old['version']):
                raise ValueError('拒绝降级')
        self.snapshot.unlink(missing_ok=True)
        with closing(sqlite3.connect(self.db.as_uri() + '?mode=rw', uri=True)) as source:
            with closing(sqlite3.connect(self.snapshot)) as dest:
                source.backup(dest, pages=4096)
        self.save(trial=operation)
        return candidate

    def load(self, identifier):
        self.cleanup()
        self.work = tempfile.TemporaryDirectory(prefix='sakubot-worker-')
        return unpack(self.root / identifier, Path(self.work.name))

    def cleanup(self):
        if self.work:
            self.work.cleanup()
            self.work = None

    def select(self, operation=''):
        if operation:
            try:
                return self.prepare(operation)
            except Exception as exc:
                print('SakuBot: update preparation failed:', type(exc).__name__, flush=True)
                if self.state.get('trial'):
                    self.rollback()
        # Resolve the actual worker without modifying the data volume first.
        version = ''
        self.active = ''
        for key in ('current', 'previous'):
            identifier = self.state.get(key)
            if identifier:
                try:
                    version = self.load(identifier)
                except Exception as exc:
                    print('SakuBot: skipped incompatible or damaged bundle:', type(exc).__name__, flush=True)
                    continue
                self.active = identifier
                break
        if not self.active:
            self.cleanup()
        guard(self.root.parent, version or __version__)
        if self.state.get('trial'):
            self.rollback()
        if self.active and self.active != self.state.get('current'):
            self.save(current=self.active, previous='')
        if self.root.exists():
            self.snapshot.unlink(missing_ok=True)
            keep = {self.state.get('current'), self.state.get('previous')}
            for path in self.root.iterdir():
                if path.name not in keep and re.fullmatch('[a-f0-9]{32}|download-[a-z0-9_]+', path.name):
                    shutil.rmtree(path, ignore_errors=True)
        return version

    def confirm(self):
        trial = self.state['trial']
        self.save(current=trial, previous=self.active, trial='')
        self.active = trial
        self.snapshot.unlink(missing_ok=True)


async def healthy(boot, version):
    consecutive = 0
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        async with asyncio.timeout(180):
            while True:
                try:
                    result = await client.get('http://127.0.0.1:6190/api/update-health',
                                              headers={'X-SakuBot-Boot': boot})
                    if result.status_code == 503:
                        return False
                    if result.status_code == 200 and result.json() == version:
                        consecutive += 1
                        if consecutive >= 5:
                            return True
                    else:
                        consecutive = 0
                except (httpx.HTTPError, ValueError):
                    consecutive = 0
                await asyncio.sleep(1)
