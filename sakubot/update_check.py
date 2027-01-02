"""Notify the console when a newer SakuBot release is available."""
import asyncio
import re
import os
import time
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlsplit

import httpx
from packaging.version import InvalidVersion, Version

from . import __version__
from .runtime_info import local_runtime_version

REPOSITORY = 'sakulin2025/SakuBot'
API_URL = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
ATOM_URL = f'https://github.com/{REPOSITORY}/releases.atom'
MANIFEST_ASSET_NAME = 'release-manifest.json'
MANIFEST_MAX_BYTES = 64 * 1024
SUCCESS_TTL = 6 * 60 * 60
FAILURE_TTL = 30 * 60
IGNORED_KEY = 'update_check:ignored_version'
SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
TAG = re.compile(r'[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def release_url(value):
    if not isinstance(value, str) or len(value) > 500:
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    return (url.scheme == 'https' and url.hostname == 'github.com' and port is None
            and not url.username and not url.password and not url.query and not url.fragment
            and url.path.lower().startswith('/sakulin2025/sakubot/releases/'))


def release_asset_url(value, *, tag=None):
    if not isinstance(value, str) or len(value) > 500:
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    if not (url.scheme == 'https' and url.hostname == 'github.com' and port is None
            and not url.username and not url.password and not url.query and not url.fragment):
        return False
    path = url.path
    if '..' in path or '\\' in path:
        return False
    parts = [part for part in path.split('/') if part]
    if len(parts) != 6:
        return False
    owner, repo, releases, download, asset_tag, filename = parts
    if (owner.lower(), repo.lower(), releases.lower(), download.lower()) != (
        'sakulin2025', 'sakubot', 'releases', 'download'
    ):
        return False
    if filename != MANIFEST_ASSET_NAME or not TAG.fullmatch(asset_tag):
        return False
    if tag is not None and asset_tag != tag:
        return False
    return True


def manifest_download_url(data, tag):
    if not isinstance(data, dict) or not isinstance(tag, str) or not TAG.fullmatch(tag):
        return None
    assets = data.get('assets')
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            if asset.get('name') != MANIFEST_ASSET_NAME:
                continue
            candidate = asset.get('browser_download_url')
            if release_asset_url(candidate, tag=tag):
                return candidate
        return None
    if assets is None:
        candidate = f'https://github.com/{REPOSITORY}/releases/download/{tag}/{MANIFEST_ASSET_NAME}'
        return candidate if release_asset_url(candidate, tag=tag) else None
    return None


def parse_release_manifest(data, *, expected_version=None):
    if not isinstance(data, dict):
        return None
    manifest_version = data.get('version')
    if expected_version is not None and manifest_version is not None:
        if not isinstance(manifest_version, str) or manifest_version != expected_version:
            return None
    runtime_version = data.get('runtime_version')
    min_runtime_version = data.get('min_runtime_version')
    if not (_positive_int(runtime_version) and _positive_int(min_runtime_version)):
        return None
    if min_runtime_version > runtime_version:
        return None
    return {
        'runtime_version': runtime_version,
        'min_runtime_version': min_runtime_version,
    }


def classify_runtime_compatibility(local_runtime, manifest):
    if not _positive_int(local_runtime) or not isinstance(manifest, dict):
        return {
            'runtime_version': None,
            'min_runtime_version': None,
            'update_mode': 'unknown',
            'runtime_upgrade_optional': False,
        }
    runtime_version = manifest.get('runtime_version')
    min_runtime_version = manifest.get('min_runtime_version')
    if not (_positive_int(runtime_version) and _positive_int(min_runtime_version)):
        return {
            'runtime_version': None,
            'min_runtime_version': None,
            'update_mode': 'unknown',
            'runtime_upgrade_optional': False,
        }
    if local_runtime < min_runtime_version:
        return {
            'runtime_version': runtime_version,
            'min_runtime_version': min_runtime_version,
            'update_mode': 'image_required',
            'runtime_upgrade_optional': False,
        }
    return {
        'runtime_version': runtime_version,
        'min_runtime_version': min_runtime_version,
        'update_mode': 'incremental',
        'runtime_upgrade_optional': local_runtime < runtime_version,
    }


def latest_release(data):
    if not isinstance(data, dict) or data.get('draft') or data.get('prerelease'):
        return None
    tag = data.get('tag_name')
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        return None
    version = tag[1:] if tag[:1] in ('v', 'V') else tag
    try:
        newer = Version(version) > Version(__version__)
    except InvalidVersion:
        return None
    url = data.get('html_url')
    if not newer or not release_url(url):
        return None
    published = data.get('published_at')
    return {
        'version': version,
        'tag': tag,
        'url': url,
        'published_at': published if isinstance(published, str) else '',
    }


def latest_atom_entry(text):
    if not isinstance(text, str) or len(text) > 1_000_000:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    namespace = '{http://www.w3.org/2005/Atom}'
    for entry in root.findall(namespace + 'entry'):
        link = entry.find(namespace + 'link')
        href = link.get('href', '') if link is not None else ''
        match = re.search(r'/releases/tag/([^/?#]+)$', href)
        if not match:
            continue
        tag = unquote(match.group(1))
        if not TAG.fullmatch(tag):
            continue
        updated = entry.findtext(namespace + 'updated') or ''
        return {
            'tag_name': tag,
            'html_url': href,
            'draft': False,
            'prerelease': False,
            'published_at': updated,
        }
    return None


async def _noop_manifest(_url):
    return None


class UpdateChecker:
    def __init__(self, store, *, request=None, manifest_request=None,
                 runtime_version_provider=None, clock=time.monotonic):
        self.store = store
        self._request = request or self._request_release
        if manifest_request is not None:
            self._manifest_request = manifest_request
        elif request is None:
            self._manifest_request = self._request_manifest
        else:
            self._manifest_request = _noop_manifest
        self._runtime_version = runtime_version_provider or local_runtime_version
        self._clock = clock
        self._lock = asyncio.Lock()
        self._checked = False
        self._checked_at = 0.0
        self._ttl = 0.0
        self._cached = None
        self._error = ''

    async def _request_release(self):
        headers = {
            'Accept': 'application/vnd.github+json',
            'User-Agent': f'SakuBot/{__version__}',
        }
        api_error = None
        async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client:
            try:
                response = await client.get(API_URL, headers=headers)
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                try:
                    return response.json()
                except ValueError:
                    return None
            except Exception as exc:
                api_error = exc
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=True) as client:
                response = await client.get(ATOM_URL, headers={
                    'Accept': 'application/atom+xml',
                    'User-Agent': f'SakuBot/{__version__}',
                })
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                return latest_atom_entry(response.text)
        except Exception:
            if isinstance(api_error, httpx.HTTPStatusError):
                code = api_error.response.status_code
                if code in (403, 429):
                    raise RuntimeError(f'GitHub API 请求受限（HTTP {code}）') from None
                raise RuntimeError(f'GitHub API 请求失败（HTTP {code}）') from None
            if isinstance(api_error, RuntimeError):
                raise api_error
            raise RuntimeError(f'网络请求失败（{type(api_error).__name__}）') from None

    async def _request_manifest(self, url):
        if not release_asset_url(url):
            return None
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=True) as client:
                response = await client.get(url, headers={
                    'Accept': 'application/json',
                    'User-Agent': f'SakuBot/{__version__}',
                })
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                if len(response.content) > MANIFEST_MAX_BYTES:
                    return None
                return response.json()
        except Exception:
            return None

    async def _resolve_latest(self):
        raw = await self._request()
        value = latest_release(raw)
        if value is None:
            return None
        manifest = None
        document = None
        asset_url = manifest_download_url(raw, value['tag'])
        if asset_url:
            try:
                document = await self._manifest_request(asset_url)
                manifest = parse_release_manifest(
                    document,
                    expected_version=value['version'],
                )
            except Exception:
                manifest = None
        compat = classify_runtime_compatibility(self._runtime_version(), manifest)
        if compat['update_mode'] == 'incremental':
            from .overlay import verify, ASSET
            try:
                verify(document, value['version'])
                assets = raw.get('assets')
                if (os.getenv('SAKUBOT_IMAGE_BOOT') != '1' or not os.getenv('SAKUBOT_SUPERVISOR_PORT')
                        or (isinstance(assets, list) and not any(isinstance(a, dict) and a.get('name') == ASSET for a in assets))):
                    raise ValueError()
            except ValueError:
                compat.update(update_mode='unknown', runtime_upgrade_optional=False)
        return {**value, **compat}

    async def _latest(self, *, force=False):
        if not force and self._checked and self._clock() - self._checked_at < self._ttl:
            return self._cached
        async with self._lock:
            if not force and self._checked and self._clock() - self._checked_at < self._ttl:
                return self._cached
            try:
                value = await self._resolve_latest()
                ttl = SUCCESS_TTL
                self._error = ''
            except Exception as exc:
                value = None
                ttl = FAILURE_TTL
                self._error = (str(exc)[:300] if isinstance(exc, (ValueError, RuntimeError))
                               else f'网络请求失败（{type(exc).__name__}）')
            self._cached = value
            self._checked = True
            self._checked_at = self._clock()
            self._ttl = ttl
            return value

    def _ignored(self):
        value = self.store.kv_get(IGNORED_KEY)
        return value if isinstance(value, str) else ''

    async def ignore(self, version):
        if not isinstance(version, str) or not SEMVER.fullmatch(version):
            raise ValueError('版本号无效')
        latest = await self._latest()
        self.store.kv_set(IGNORED_KEY, version)
        return self._payload(latest, version)

    def _payload(self, latest, ignored):
        return {
            'current': __version__,
            'current_runtime_version': self._runtime_version(),
            'latest': latest,
            'available': latest is not None and latest['version'] != ignored,
            'ignored_version': ignored,
            'error': self._error,
        }

    async def snapshot(self, *, force=False):
        latest = await self._latest(force=force)
        return self._payload(latest, self._ignored())
