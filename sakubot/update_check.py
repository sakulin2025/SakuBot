"""Notify the console when a newer SakuBot release is available."""
import asyncio
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlsplit

import httpx
from packaging.version import InvalidVersion, Version

from . import __version__

REPOSITORY = 'sakulin2025/SakuBot'
API_URL = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
ATOM_URL = f'https://github.com/{REPOSITORY}/releases.atom'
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

    async def _latest(self, *, force=False):
        if not force and self._checked and self._clock() - self._checked_at < self._ttl:
            return self._cached
        async with self._lock:
            if not force and self._checked and self._clock() - self._checked_at < self._ttl:
                return self._cached
            try:
                value = latest_release(await self._request())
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
            'latest': latest,
            'available': latest is not None and latest['version'] != ignored,
            'ignored_version': ignored,
            'error': self._error,
        }

    async def snapshot(self, *, force=False):
        latest = await self._latest(force=force)
        return self._payload(latest, self._ignored())
