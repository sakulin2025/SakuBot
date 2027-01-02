"""Signed application bundles. The image supervisor verifies again on every boot."""
import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from packaging.version import Version

from . import __version__
from .runtime_info import read_image_runtime_info

ASSET = 'sakubot-app.zip'
PUBLIC_KEY = Path(__file__).with_name('update.pub')
REQUIRED = {'sakubot/__init__.py', 'sakubot/__main__.py', 'sakubot/web.py',
            'sakubot/static/index.html', 'plugin-sdk/build-page.mjs'}


def canonical(data):
    return json.dumps({k: v for k, v in data.items() if k != 'signature'},
                      sort_keys=True, separators=(',', ':')).encode()


def verify(data, version=None):
    if not isinstance(data, dict):
        raise ValueError('更新清单缺失')
    try:
        signature = base64.b64decode(data.get('signature', ''), validate=True)
        load_pem_public_key(PUBLIC_KEY.read_bytes()).verify(signature, canonical(data))
    except (InvalidSignature, ValueError, TypeError, OSError):
        raise ValueError('更新清单签名无效') from None
    image = read_image_runtime_info()
    app = data.get('version')
    artifact = data.get('overlay')
    low, high = data.get('min_runtime_version'), data.get('runtime_version')
    if (not image or not re.fullmatch(r'sha256:[a-f0-9]{64}', image['runtime_fingerprint'])
            or type(low) is not int or type(high) is not int
            or not 1 <= low <= high or image['runtime_version'] < low
            or (image['runtime_version'] == high and image['runtime_fingerprint'] != data.get('runtime_fingerprint'))
            or data.get('schema_version') != 1 or not isinstance(app, str)
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', app)
            or data.get('tag') != 'v' + app or (version and app != version)
            or Version(app) <= Version(__version__)
            or not isinstance(artifact, dict) or artifact.get('name') != ASSET
            or not re.fullmatch('[a-f0-9]{64}', str(artifact.get('sha256')))
            or type(artifact.get('size')) is not int or artifact['size'] <= 0):
        raise ValueError('镜像或更新包不兼容')
    return artifact


def unpack(folder, target):
    data = json.loads((folder / 'manifest.json').read_text())
    artifact = verify(data)
    with (folder / ASSET).open('rb') as stream:
        if (os.fstat(stream.fileno()).st_size != artifact['size']
                or hashlib.file_digest(stream, 'sha256').hexdigest() != artifact['sha256']):
            raise ValueError('更新包校验失败')
        with zipfile.ZipFile(stream) as archive:
            if not REQUIRED.issubset(archive.namelist()):
                raise ValueError('更新包内容不完整')
            for name in archive.namelist():
                parts = name.split('/')
                if (parts[0] not in ('sakubot', 'plugin-sdk') or '\\' in name
                        or any(p in ('', '.', '..', 'node_modules') for p in parts)):
                    raise ValueError('更新包路径无效')
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, path.open('xb') as dest:
                    shutil.copyfileobj(source, dest)
    for name in ('plugin-sdk/node_modules', 'plugin-wheels', 'preinstalled'):
        (target / name).symlink_to(Path('/app') / name)
    return data['version']


async def stage(control, op):
    runtime = control.runtime
    from .update_check import REPOSITORY, latest_release, manifest_download_url
    progress = lambda n, text: control.operations.progress(op['id'], n, text)
    progress(2, '核对发行版本')
    checker = runtime.update_check
    raw = await checker._request()
    release = latest_release(raw)
    version = op['payload']['version']
    if not release or release['version'] != version:
        raise ValueError('发行版本已变化，请重新检查更新')
    url = manifest_download_url(raw, release['tag'])
    data = await checker._manifest_request(url) if url else None
    artifact = verify(data, version)
    root = runtime.config.root / 'updates'
    root.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=root, prefix='download-'))
    try:
        url = f'https://github.com/{REPOSITORY}/releases/download/v{version}/{ASSET}'
        async with httpx.AsyncClient(timeout=60, trust_env=False, follow_redirects=True) as client:
            async with client.stream('GET', url) as response:
                response.raise_for_status()
                with (folder / ASSET).open('wb') as output:
                    last = -1
                    async for chunk in response.aiter_bytes(262144):
                        output.write(chunk)
                        if output.tell() > artifact['size']:
                            raise ValueError('更新包大小异常')
                        percent = 5 + output.tell() * 65 // artifact['size']
                        if percent != last:
                            progress(percent, '下载 v' + version)
                            last = percent
                    os.fsync(output.fileno())
        with (folder / 'manifest.json').open('w') as metadata:
            json.dump(data, metadata)
            metadata.flush()
            os.fsync(metadata.fileno())
        progress(75, '校验并检查更新包')
        with tempfile.TemporaryDirectory() as temp:
            await asyncio.to_thread(unpack, folder, Path(temp))
        if shutil.disk_usage(root).free < (root.parent / 'sakubot.sqlite3').stat().st_size + 128*1024**2:
            raise ValueError('磁盘空间不足，无法创建数据库快照')
        folder.rename(root / op['id'])
        progress(85, '重启并验证新版本')
        await control.restart.execute(op)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def recover(control):
    if getattr(control, '_update_recovered', False):
        return True
    trial = os.getenv('SAKUBOT_TRIAL')
    active = os.getenv('SAKUBOT_ACTIVE_UPDATE')
    if trial:
        state = json.loads((control.runtime.config.root / 'updates/state.json').read_text())
        if state.get('trial'):
            return False
        active = state.get('current')
        from .data_version import guard
        guard(control.runtime.config.root, __version__, record=True)
        os.environ.pop('SAKUBOT_TRIAL', None)
    rows = control.runtime.store.rows(
        "SELECT id FROM system_operations WHERE action='system.update' AND status='restarting' AND boot_id<>?",
        (control.boot_id,))
    for row in rows:
        if row['id'] == active:
            control.operations.update(active, 'done', result={'message': '已更新至 v' + __version__})
        else:
            control.operations.update(row['id'], 'failed', error='更新中断或启动验证失败，已保留原版本')
    control._update_recovered = True
    return True
