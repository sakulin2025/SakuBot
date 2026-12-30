"""Notify the console when a newer SakuBot release is available."""
import asyncio
import re
import time
from urllib.parse import urlsplit

import httpx
from packaging.version import InvalidVersion, Version

from . import __version__

REPOSITORY = 'sakulin2025/SakuBot'
API_URL = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
SUCCESS_TTL = 6 * 60 * 60
FAILURE_TTL = 30 * 60
IGNORED_KEY = 'update_check:ignored_version'
SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
TAG = re.compile(r'[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')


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


class UpdateChecker:
    def __init__(self, store, *, request=None, clock=time.monotonic):
        self.store = store
        self._request = request or self._request_release
        self._clock = clock
        self._lock = asyncio.Lock()
        self._checked = False
        self._checked_at = 0.0
        self._ttl = 0.0
        self._cached = None

    async def _request_release(self):
        async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client:
            response = await client.get(API_URL, headers={
                'Accept': 'application/vnd.github+json',
                'User-Agent': f'SakuBot/{__version__}',
            })
            if response.status_code == 404:
                return None
            response.raise_for_status()
            try:
                return response.json()
            except ValueError:
                return None

    async def _latest(self):
        if self._checked and self._clock() - self._checked_at < self._ttl:
            return self._cached
        async with self._lock:
            if self._checked and self._clock() - self._checked_at < self._ttl:
                return self._cached
            try:
                value = latest_release(await self._request())
                ttl = SUCCESS_TTL
            except Exception:
                value = None
                ttl = FAILURE_TTL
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

    @staticmethod
    def _payload(latest, ignored):
        return {
            'current': __version__,
            'latest': latest,
            'available': latest is not None and latest['version'] != ignored,
            'ignored_version': ignored,
        }

    async def snapshot(self):
        latest = await self._latest()
        return self._payload(latest, self._ignored())
