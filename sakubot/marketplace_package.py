"""Validate a catalog release and stage its compiled archive for normal plugin installation."""
import asyncio
import hashlib
import json
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx
from packaging.version import Version

from .plugin_build import SEMVER
from .plugin_packages import MAX_EXPANDED, MAX_FILES

LOCAL_MARKET = Path('/opt/sakubot-marketplace')
PUBLISHER = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?')
SHA256 = re.compile(r'[a-f0-9]{64}')


def release_version(value):
    if not isinstance(value, str) or len(value) > 80 or not SEMVER.fullmatch(value):
        raise ValueError('市场版本须为 SemVer')
    return Version(value)


def distribution_metadata(entry):
    revision = entry.get('revision')
    web = entry.get('web')
    if type(revision) is not int or revision < 1 or not isinstance(web, dict):
        raise ValueError('市场发行修订号或构建信息无效')
    mode = web.get('build')
    if mode not in ('sdk', 'prebuilt', 'none'):
        raise ValueError('未知的市场构建方式')
    if mode == 'sdk':
        release_version(web.get('sdk_version'))
        if not re.fullmatch('[a-f0-9]{40}', str(web.get('sdk_commit', ''))) or (
                type(web.get('generation')) is not int or web['generation'] < 1):
            raise ValueError('SDK 构建信息无效')
    return {'package_id': entry['package_id'], 'version': entry['version'],
            'revision': revision, 'web': web}


def release_key(binding):
    return release_version(binding.get('version')), binding.get('revision', 0)


def download_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value:
        raise ValueError('安装包地址无效')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment or parsed.port == 0):
        raise ValueError('市场安装包必须使用无凭据的 HTTPS 地址')
    return value


async def download(url, path, digest):
    sha = hashlib.sha256()
    async with httpx.AsyncClient(timeout=30) as client:
        for _ in range(6):
            async with client.stream('GET', download_url(url)) as response:
                if response.is_redirect and response.has_redirect_location:
                    url = urljoin(url, response.headers['location'])
                    continue
                if response.status_code != 200:
                    raise ValueError(f'下载安装包失败（HTTP {response.status_code}）')
                with path.open('xb') as output:
                    async for chunk in response.aiter_bytes():
                        sha.update(chunk)
                        output.write(chunk)
                if sha.hexdigest() != digest:
                    raise ValueError('市场安装包 SHA-256 校验失败')
                return
    raise ValueError('安装包重定向次数过多')


def unpack(path, destination, name, version, binding=None):
    with zipfile.ZipFile(path) as archive:
        files = archive.infolist()
        if len(files) > MAX_FILES or sum(item.file_size for item in files) > MAX_EXPANDED:
            raise ValueError('插件包解压体积或文件数超限')
        seen = set()
        for item in files:
            key = item.filename
            relative = PurePosixPath(key)
            if (not relative.parts or relative.is_absolute() or '..' in relative.parts
                    or ':' in key or '\\' in key or relative in seen
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError('插件包包含无效路径、重复文件或符号链接')
            if (relative.parts[0] == 'web' and relative.parts[:2] != ('web', 'dist')
                    and not (relative.parts == ('web',) and item.is_dir())):
                raise ValueError('市场安装包仅允许 web/dist 页面产物')
            if relative.suffix.lower() in {'.pyd', '.dll', '.dylib', '.so', '.pyc'} or '.so.' in relative.name:
                raise ValueError('市场安装包包含不支持的原生库或字节码')
            seen.add(relative)
        if PurePosixPath('plugin.json') not in seen or PurePosixPath('__init__.py') not in seen:
            raise ValueError('市场安装包缺少清单或入口')
        archive.extractall(destination)
    manifest = json.loads((destination / 'plugin.json').read_text(encoding='utf-8-sig'))
    if not isinstance(manifest, dict) or manifest.get('name') != name.partition('@')[0] or manifest.get('version') != version:
        raise ValueError('市场安装包 ID 或版本与索引不一致')

    if binding is not None:
        metadata = destination / 'sakubot-release.json'
        if not metadata.is_file() or json.loads(metadata.read_bytes()) != distribution_metadata(binding):
            raise ValueError('安装包发布者、修订号或构建信息与索引不一致')
        mode = binding['web']['build']
        if (mode == 'none' and any((destination / path).is_file() for path in ('web/index.html', 'web/dist/index.html'))) or (
                mode != 'none' and not (destination / 'web/dist/index.html').is_file()):
            raise ValueError('安装包页面与构建声明不一致')


async def stage_release(stage, release, name, *, local_directory=None):
    archive = stage / 'release.zip'
    if release.get('local_market'):
        filename = urlsplit(release['url']).path.rsplit('/', 1)[-1]
        if not re.fullmatch(r'[a-zA-Z0-9._+-]+[.]zip', filename):
            raise ValueError('本地市场安装包名称无效')
        archive = (local_directory or LOCAL_MARKET) / filename
        if archive.is_symlink() or not archive.is_file():
            raise ValueError('本地市场安装包不存在')
        with archive.open('rb') as source:
            digest = await asyncio.to_thread(hashlib.file_digest, source, 'sha256')
            if digest.hexdigest() != release['sha256']:
                raise ValueError('市场安装包 SHA-256 校验失败')
            source.seek(0)
            await asyncio.to_thread(unpack, source, stage / 'repo', name, release['version'], release['marketplace'])
        return release['sha256']
    await download(release['url'], archive, release['sha256'])
    await asyncio.to_thread(unpack, archive, stage / 'repo', name, release['version'], release['marketplace'])
    return release['sha256']
