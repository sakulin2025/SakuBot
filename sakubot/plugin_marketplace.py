"""GitHub PR-based plugin marketplace service with multi-source caching, mirrors, and Git install handoff."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from urllib.parse import quote, urljoin, urlsplit

import httpx
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from . import __version__, plugin_git
from .components import ALIASES, RETIRED, builtin, required

CONFIG_KEY = 'marketplace:config'
CACHE_KEY = 'marketplace:cache'
DEFAULT_SOURCE_ID = 'official'
DEFAULT_REPOSITORY = 'sakulin2025/sakubot-marketplace'
DEFAULT_BRANCH = 'main'
DEFAULT_PATH = 'index.json'

SUCCESS_TTL = 15 * 60
FAILURE_TTL = 2 * 60
HTTP_TIMEOUT = 15
MAX_INDEX_BYTES = 5 * 1024 * 1024
MAX_SOURCES = 20
MAX_REDIRECTS = 3

GITHUB_TOKEN_HOSTS = frozenset({'api.github.com', 'raw.githubusercontent.com'})

SOURCE_ID_RE = re.compile(r'^[a-z][a-z0-9_-]{0,39}$')
PLUGIN_ID_RE = re.compile(r'^[a-z][a-z0-9_]{0,40}$')
REPO_SLUG_RE = re.compile(r'^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$')
ICON_RE = re.compile(r'^[a-z][a-z0-9_-]{0,31}$')

CATEGORIES = (
    {'id': 'messaging', 'label': '消息渠道'},
    {'id': 'integration', 'label': '外部集成'},
    {'id': 'media', 'label': '音视频与媒体'},
    {'id': 'smart_home', 'label': '智能家居'},
    {'id': 'productivity', 'label': '效率工具'},
    {'id': 'utility', 'label': '实用工具'},
    {'id': 'other', 'label': '其他'},
)
CATEGORY_IDS = frozenset(item['id'] for item in CATEGORIES)


def _has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def default_repository() -> str:
    env = os.environ.get('SAKUBOT_MARKETPLACE_REPO', '').strip()
    if env and REPO_SLUG_RE.fullmatch(env):
        return env
    return DEFAULT_REPOSITORY


def default_source() -> dict:
    return {
        'id': DEFAULT_SOURCE_ID,
        'name': '官方插件市场',
        'kind': 'github',
        'repository': default_repository(),
        'branch': DEFAULT_BRANCH,
        'path': DEFAULT_PATH,
        'url': '',
        'submit_pr_url': '',
        'enabled': True,
        'builtin': True,
    }


def default_config() -> dict:
    return {
        'sources': [default_source()],
        'raw_mirror': '',
        'git_mirror': '',
        'github_token': '',
    }


def validate_http_url(value, label, *, required_field=False, allow_query=True, max_len=2000) -> str:
    if value in (None, ''):
        if required_field:
            raise ValueError(f'{label}不能为空')
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{label}无效')
    url = value.strip()
    if not url:
        if required_field:
            raise ValueError(f'{label}不能为空')
        return ''
    if len(url) > max_len or _has_control(url) or any(ch.isspace() for ch in url) or '\\' in url:
        raise ValueError(f'{label}格式无效')
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ValueError(f'{label}格式无效') from None
    if parsed.scheme.lower() not in ('https', 'http') or not parsed.hostname:
        raise ValueError(f'{label}仅支持 http(s):// 地址')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f'{label}不能包含账号或密码')
    if parsed.fragment:
        raise ValueError(f'{label}不能包含片段标识')
    if not allow_query and parsed.query:
        raise ValueError(f'{label}不能包含查询参数')
    return url


def validate_index_path(value) -> str:
    if value in (None, ''):
        return DEFAULT_PATH
    if not isinstance(value, str):
        raise ValueError('索引路径无效')
    path = value.strip().lstrip('/')
    if not path:
        return DEFAULT_PATH
    if len(path) > 200 or '\\' in path or _has_control(path) or any(ch.isspace() for ch in path):
        raise ValueError('索引路径无效')
    parts = path.split('/')
    if any(not part or part in ('.', '..') for part in parts) or not path.lower().endswith('.json'):
        raise ValueError('索引路径须为相对 .json 文件路径')
    return '/'.join(parts)


def validate_mirror(value, label) -> str:
    if value in (None, ''):
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{label}无效')
    mirror = value.strip()
    if not mirror:
        return ''
    if len(mirror) > 500 or _has_control(mirror) or any(ch.isspace() for ch in mirror) or '\\' in mirror:
        raise ValueError(f'{label}格式无效')
    sample = (
        mirror.replace('{url}', 'https://raw.githubusercontent.com/owner/repo/main/index.json')
        .replace('{owner}', 'owner')
        .replace('{repo}', 'repo')
        .replace('{branch}', 'main')
        .replace('{path}', 'index.json')
    )
    if '{' in sample or '}' in sample:
        raise ValueError(f'{label}包含不支持的占位符')
    validate_http_url(sample, label, required_field=True, allow_query=True, max_len=2000)
    return mirror


def validate_source(item, *, existing_builtin=False) -> dict:
    if not isinstance(item, dict):
        raise ValueError('市场源配置须为对象')
    source_id = item.get('id')
    if not isinstance(source_id, str) or not SOURCE_ID_RE.fullmatch(source_id.strip()):
        raise ValueError('市场源 ID 须匹配小写字母、数字、下划线或短横线')
    source_id = source_id.strip()
    name = item.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or _has_control(name):
        raise ValueError('市场源名称须为 1～60 字')
    name = name.strip()
    kind = item.get('kind')
    if kind not in ('github', 'url'):
        raise ValueError('市场源类型须为 github 或 url')
    enabled = item.get('enabled', True)
    if type(enabled) is not bool:
        raise ValueError('市场源启用状态无效')
    is_builtin = existing_builtin or source_id == DEFAULT_SOURCE_ID

    if kind == 'github':
        repo = item.get('repository')
        if not isinstance(repo, str) or not REPO_SLUG_RE.fullmatch(repo.strip()):
            raise ValueError('GitHub 仓库须为 owner/repo 格式')
        repo = repo.strip()
        branch = plugin_git.validate_ref(item.get('branch', DEFAULT_BRANCH)) or DEFAULT_BRANCH
        path = validate_index_path(item.get('path', DEFAULT_PATH))
        return {
            'id': source_id,
            'name': name,
            'kind': 'github',
            'repository': repo,
            'branch': branch,
            'path': path,
            'url': '',
            'submit_pr_url': validate_http_url(item.get('submit_pr_url', ''), '提交 PR 链接'),
            'enabled': enabled,
            'builtin': is_builtin,
        }

    url = validate_http_url(item.get('url'), '索引地址', required_field=True)
    submit_pr_url = validate_http_url(item.get('submit_pr_url', ''), '提交 PR 链接')
    return {
        'id': source_id,
        'name': name,
        'kind': 'url',
        'repository': '',
        'branch': '',
        'path': '',
        'url': url,
        'submit_pr_url': submit_pr_url,
        'enabled': enabled,
        'builtin': is_builtin,
    }


def _is_github_token_host(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme.lower() == 'https' and (parsed.hostname or '').lower() in GITHUB_TOKEN_HOSTS


def resolve_index_url(source: dict, raw_mirror: str = '') -> tuple[str, bool]:
    """Return (fetch_url, allow_github_token)."""
    if source['kind'] == 'url':
        url = source['url']
        return url, _is_github_token_host(url)
    repo = source['repository']
    owner, _, repo_name = repo.partition('/')
    branch = quote(source['branch'], safe='/')
    path = quote(source['path'], safe='/')
    canonical = f'https://raw.githubusercontent.com/{owner}/{repo_name}/{branch}/{path}'
    if not raw_mirror:
        return canonical, True
    if any(token in raw_mirror for token in ('{owner}', '{repo}', '{branch}', '{path}')):
        url = (
            raw_mirror.replace('{owner}', owner)
            .replace('{repo}', repo_name)
            .replace('{branch}', branch)
            .replace('{path}', path)
        )
    elif '{url}' in raw_mirror:
        url = raw_mirror.replace('{url}', canonical)
    else:
        url = raw_mirror.rstrip('/') + '/' + canonical
    return url, _is_github_token_host(url)


def rewrite_git_url(repo_url: str, git_mirror: str = '') -> str:
    if not git_mirror:
        return repo_url
    parsed = urlsplit(repo_url)
    if parsed.scheme.lower() != 'https' or (parsed.hostname or '').lower() != 'github.com':
        return repo_url
    if '{url}' in git_mirror:
        return git_mirror.replace('{url}', repo_url)
    return git_mirror.rstrip('/') + '/' + repo_url


def normalize_repo_key(url: str, git_mirror: str = '') -> str:
    if not isinstance(url, str) or not url.strip():
        return ''
    text = url.strip()
    if git_mirror and '{url}' not in git_mirror:
        prefix = git_mirror.rstrip('/') + '/'
        if text.startswith(prefix):
            text = text[len(prefix):]
    if '://' not in text:
        return text.rstrip('/').removesuffix('.git').lower()
    try:
        parsed = urlsplit(text)
    except ValueError:
        return text
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or '').lower()
    try:
        port = f':{parsed.port}' if parsed.port else ''
    except ValueError:
        port = ''
    path = parsed.path.rstrip('/')
    if path.lower().endswith('.git'):
        path = path[:-4]
    if host == 'github.com':
        path = path.lower()
    return f'{scheme}://{host}{port}{path}'


def check_compatibility(requires_sakubot: str) -> tuple[bool, str]:
    if not requires_sakubot:
        return True, ''
    try:
        spec = SpecifierSet(requires_sakubot)
    except InvalidSpecifier:
        return False, f'兼容版本范围无效：{requires_sakubot}'
    if not spec.contains(__version__, prereleases=True):
        return False, f'需要 SakuBot {requires_sakubot}，当前版本为 {__version__}'
    return True, ''


def _safe_plugin_repo(url: object, *, allow_file_repo: bool = False) -> str:
    cleaned = plugin_git.validate_url(url)
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower() if '://' in cleaned else ''
    allowed = ('https', 'file') if allow_file_repo else ('https',)
    if scheme not in allowed:
        raise ValueError('市场插件仓库必须使用 https:// 地址')
    return cleaned


def _safe_link(value: object) -> str:
    try:
        return validate_http_url(value, '链接', required_field=False, max_len=500)
    except ValueError:
        return ''


def _sanitize_plugin(raw: object, *, allow_file_repo: bool = False) -> dict | None:
    if not isinstance(raw, dict):
        return None
    plugin_id = raw.get('id')
    if (not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id)
            or required(plugin_id) or builtin(plugin_id)
            or plugin_id in ALIASES or plugin_id in RETIRED):
        return None
    try:
        repo = _safe_plugin_repo(raw.get('repo'), allow_file_repo=allow_file_repo)
        ref = plugin_git.validate_ref(raw.get('ref', ''))
        subdir = plugin_git.validate_subdir(raw.get('subdir', ''))
    except ValueError:
        return None

    name = str(raw.get('name') or plugin_id).strip()[:60] or plugin_id
    summary = str(raw.get('summary') or '').strip()[:200]
    author_raw = raw.get('author')
    if isinstance(author_raw, dict):
        author_name = str(author_raw.get('name') or '').strip()[:60]
        author_github = str(author_raw.get('github') or '').strip()[:40]
        author_url = _safe_link(author_raw.get('url') or (f'https://github.com/{author_github}' if author_github else ''))
    elif isinstance(author_raw, str):
        author_name = author_raw.strip()[:60]
        author_github = ''
        author_url = ''
    else:
        author_name, author_github, author_url = '', '', ''

    homepage = _safe_link(raw.get('homepage'))
    if not homepage and repo.startswith('https://'):
        homepage = repo[:-4] if repo.endswith('.git') else repo

    category = raw.get('category')
    if not isinstance(category, str) or category not in CATEGORY_IDS:
        category = 'other'

    tags_raw = raw.get('tags') if isinstance(raw.get('tags'), list) else []
    tags = []
    for tag in tags_raw[:8]:
        if isinstance(tag, str) and 1 <= len(tag.strip()) <= 24 and not _has_control(tag):
            clean = tag.strip().lower()
            if clean not in tags:
                tags.append(clean)

    icon = raw.get('icon')
    icon = icon.strip() if isinstance(icon, str) and ICON_RE.fullmatch(icon.strip()) else 'plugins'
    license_name = str(raw.get('license') or '').strip()[:40]
    version = str(raw.get('version') or '').strip()[:40]
    requires_sakubot = str(raw.get('requires_sakubot') or '').strip()[:80]
    page_mode = raw.get('page_mode') if raw.get('page_mode') in ('source', 'prebuilt', 'none') else 'none'
    deps_raw = raw.get('dependencies') if isinstance(raw.get('dependencies'), list) else []
    dependencies = [str(item).strip()[:120] for item in deps_raw[:30] if isinstance(item, str) and item.strip()]
    commit = str(raw.get('commit') or raw.get('latest_commit') or '').strip().lower()
    if commit and not plugin_git.HEX_REF.fullmatch(commit):
        commit = ''
    updated_at = str(raw.get('updated_at') or '').strip()[:40]
    stars = raw.get('stars') if type(raw.get('stars')) is int and raw.get('stars') >= 0 else 0

    return {
        'id': plugin_id,
        'name': name,
        'summary': summary,
        'author': {'name': author_name, 'github': author_github, 'url': author_url},
        'repo': repo,
        'commit': commit,
        'ref': ref,
        'subdir': subdir,
        'homepage': homepage,
        'category': category,
        'tags': tags,
        'icon': icon,
        'license': license_name,
        'verified': raw.get('verified') is True,
        'version': version,
        'requires_sakubot': requires_sakubot,
        'page_mode': page_mode,
        'dependencies': dependencies,
        'latest_commit': commit,
        'updated_at': updated_at,
        'stars': stars,
    }


def parse_index_payload(data: object, source: dict, *, allow_file_repo: bool = False) -> dict:
    if not isinstance(data, dict):
        raise ValueError('市场索引格式无效（须为 JSON 对象）')
    if data.get('schema_version') != 1:
        raise ValueError('不支持的市场索引版本')
    raw_plugins = data.get('plugins')
    if not isinstance(raw_plugins, list):
        raise ValueError('市场索引缺少 plugins 列表')

    registry_raw = data.get('registry') if isinstance(data.get('registry'), dict) else {}
    repo_slug = str(registry_raw.get('repository') or source.get('repository') or '').strip()
    if repo_slug and not REPO_SLUG_RE.fullmatch(repo_slug):
        repo_slug = source.get('repository') or ''
    branch = str(registry_raw.get('branch') or source.get('branch') or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
    submit_pr_url = _safe_link(registry_raw.get('submit_pr_url') or source.get('submit_pr_url'))
    if not submit_pr_url and repo_slug:
        submit_pr_url = f'https://github.com/{repo_slug}/new/{branch}/plugins'
    homepage = _safe_link(registry_raw.get('homepage')) or (f'https://github.com/{repo_slug}' if repo_slug else '')

    plugins = []
    seen = set()
    skipped = 0
    for item in raw_plugins:
        cleaned = _sanitize_plugin(item, allow_file_repo=allow_file_repo)
        if cleaned is None or cleaned['id'] in seen:
            skipped += 1
            continue
        seen.add(cleaned['id'])
        plugins.append(cleaned)

    return {
        'registry': {
            'name': str(registry_raw.get('name') or source['name']).strip()[:60],
            'repository': repo_slug,
            'branch': branch,
            'homepage': homepage,
            'submit_pr_url': submit_pr_url,
        },
        'generated_at': str(data.get('generated_at') or '').strip()[:40],
        'plugins': plugins,
        'skipped': skipped,
    }


def _has_update(
    item: dict,
    installed_row: dict | None,
    git_record: dict | None,
    repo_matches: bool,
    *,
    marketplace_bound_here: bool = False,
    marketplace_bound_elsewhere: bool = False,
) -> bool:
    if not installed_row or not git_record or marketplace_bound_elsewhere:
        return False
    if not marketplace_bound_here and not repo_matches:
        return False
    remote_commit = item.get('commit') or item.get('latest_commit', '')
    local_commit = str(git_record.get('commit') or '').lower()
    if remote_commit and local_commit:
        if marketplace_bound_here:
            return remote_commit != local_commit
        target_ref = item.get('ref', '')
        local_ref = str(git_record.get('ref') or '')
        local_kind = str(git_record.get('ref_kind') or 'branch')
        if not target_ref or target_ref == local_ref or local_kind == 'commit':
            if remote_commit != local_commit:
                return True
    remote_version = item.get('version', '')
    local_version = str(installed_row.get('version') or '')
    if remote_version and local_version:
        try:
            if Version(remote_version) > Version(local_version):
                return True
        except InvalidVersion:
            pass
    return False


class PluginMarketplace:
    def __init__(self, runtime, *, fetcher=None, clock=time.monotonic, allow_file_repo=False):
        self.runtime = runtime
        self.store = runtime.store
        self._fetcher = fetcher or self._http_fetch
        self._clock = clock
        self._allow_file_repo = allow_file_repo
        self._locks: dict[str, asyncio.Lock] = {}
        self._memory: dict[str, dict] = {}

    def _lock_for(self, source_id: str) -> asyncio.Lock:
        lock = self._locks.get(source_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[source_id] = lock
        return lock

    def _load_config(self) -> dict:
        saved = self.store.kv_get(CONFIG_KEY)
        if not isinstance(saved, dict):
            return default_config()
        raw_sources = saved.get('sources')
        sources = []
        seen = set()
        if isinstance(raw_sources, list):
            for entry in raw_sources:
                try:
                    clean = validate_source(entry, existing_builtin=bool(entry.get('builtin')))
                except (ValueError, AttributeError):
                    continue
                if clean['id'] in seen:
                    continue
                seen.add(clean['id'])
                sources.append(clean)
        if not any(item['id'] == DEFAULT_SOURCE_ID for item in sources):
            sources.insert(0, default_source())
        raw_mirror = saved.get('raw_mirror', '') if isinstance(saved.get('raw_mirror'), str) else ''
        git_mirror = saved.get('git_mirror', '') if isinstance(saved.get('git_mirror'), str) else ''
        token = saved.get('github_token', '') if isinstance(saved.get('github_token'), str) else ''
        return {
            'sources': sources,
            'raw_mirror': raw_mirror,
            'git_mirror': git_mirror,
            'github_token': token,
        }

    def _load_kv_cache(self) -> dict:
        cached = self.store.kv_get(CACHE_KEY, {})
        return cached if isinstance(cached, dict) else {}

    def _save_kv_cache(self, cache: dict) -> None:
        self.store.kv_set(CACHE_KEY, cache)

    async def _http_fetch(self, url: str, *, etag: str = '', token: str = '') -> dict:
        current_url = url
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=True, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                headers = {
                    'Accept': 'application/json',
                    'User-Agent': f'SakuBot/{__version__}',
                }
                if etag:
                    headers['If-None-Match'] = etag
                if token and _is_github_token_host(current_url):
                    headers['Authorization'] = f'Bearer {token}'
                async with client.stream('GET', current_url, headers=headers) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get('location', '').strip()
                        if not location:
                            raise RuntimeError('远端重定向缺少目标地址')
                        next_url = urljoin(current_url, location)
                        validate_http_url(next_url, '重定向地址', required_field=True)
                        current_url = next_url
                        continue
                    if response.status_code == 304:
                        return {
                            'status': 304,
                            'etag': response.headers.get('etag') or etag,
                        }
                    if response.status_code == 404:
                        raise RuntimeError('索引文件不存在（HTTP 404），请确认市场仓库与路径')
                    if response.status_code in (401, 403):
                        raise RuntimeError(f'访问被拒绝或触发限流（HTTP {response.status_code}）')
                    if response.status_code >= 400:
                        raise RuntimeError(f'拉取市场索引失败（HTTP {response.status_code}）')
                    buf = bytearray()
                    async for chunk in response.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > MAX_INDEX_BYTES:
                            raise ValueError('市场索引文件超过 5 MiB 上限')
                    try:
                        payload = json.loads(buf.decode('utf-8-sig'))
                    except (ValueError, UnicodeError):
                        raise ValueError('市场索引不是有效 JSON') from None
                    return {
                        'status': 200,
                        'etag': response.headers.get('etag', ''),
                        'data': payload,
                    }
        raise RuntimeError('拉取市场索引重定向次数过多')

    async def _fetch_source(self, source: dict, config: dict, *, force: bool = False) -> dict:
        source_id = source['id']
        if not source['enabled']:
            return {'status': 'disabled', 'error': '', 'fetched_at': 0.0, 'parsed': None}

        async with self._lock_for(source_id):
            now_mono = self._clock()
            mem = self._memory.get(source_id)
            if not force and mem and now_mono - mem['checked_mono'] < mem['ttl']:
                return mem['result']

            kv_cache = self._load_kv_cache()
            cached = kv_cache.get(source_id) if isinstance(kv_cache.get(source_id), dict) else None
            fetch_url, allow_token = resolve_index_url(source, config['raw_mirror'])
            token = config['github_token'] if allow_token else ''
            # Only reuse ETag when the effective fetch URL hasn't changed.
            etag = cached.get('etag', '') if cached and cached.get('fetch_url') == fetch_url else ''

            try:
                response = await self._fetcher(fetch_url, etag=etag, token=token)
                status_code = response.get('status', 200)
                if status_code == 304 and cached and isinstance(cached.get('parsed'), dict):
                    parsed = cached['parsed']
                    fetched_at = time.time()
                    cached['fetched_at'] = fetched_at
                    cached['etag'] = response.get('etag') or etag
                    kv_cache[source_id] = cached
                    self._save_kv_cache(kv_cache)
                else:
                    parsed = parse_index_payload(
                        response.get('data'), source, allow_file_repo=self._allow_file_repo
                    )
                    fetched_at = time.time()
                    kv_cache[source_id] = {
                        'fetch_url': fetch_url,
                        'etag': response.get('etag', ''),
                        'fetched_at': fetched_at,
                        'parsed': parsed,
                    }
                    self._save_kv_cache(kv_cache)
                result = {'status': 'ok', 'error': '', 'fetched_at': fetched_at, 'parsed': parsed}
                ttl = SUCCESS_TTL
            except Exception as exc:
                error = str(exc)[:300] if isinstance(exc, (ValueError, RuntimeError)) else f'网络请求失败（{type(exc).__name__}）'
                if cached and isinstance(cached.get('parsed'), dict):
                    result = {
                        'status': 'stale',
                        'error': error,
                        'fetched_at': float(cached.get('fetched_at') or 0.0),
                        'parsed': cached['parsed'],
                    }
                else:
                    result = {'status': 'error', 'error': error, 'fetched_at': 0.0, 'parsed': None}
                ttl = FAILURE_TTL

            self._memory[source_id] = {
                'checked_mono': self._clock(),
                'ttl': ttl,
                'result': result,
            }
            return result

    def _source_projection(self, source: dict, state: dict) -> dict:
        parsed = state.get('parsed') or {}
        registry = parsed.get('registry') or {}
        repo = source.get('repository') or registry.get('repository', '')
        branch = source.get('branch') or registry.get('branch') or DEFAULT_BRANCH
        submit_pr_url = registry.get('submit_pr_url') or source.get('submit_pr_url', '')
        if not submit_pr_url and repo:
            submit_pr_url = f'https://github.com/{repo}/new/{branch}/plugins'
        repository_url = registry.get('homepage') or (f'https://github.com/{repo}' if repo else '')
        return {
            'id': source['id'],
            'name': source['name'],
            'kind': source['kind'],
            'repository': source.get('repository', ''),
            'branch': source.get('branch', ''),
            'path': source.get('path', ''),
            'url': source.get('url', ''),
            'enabled': source['enabled'],
            'builtin': source['builtin'],
            'status': state['status'],
            'error': state['error'],
            'fetched_at': state['fetched_at'],
            'plugin_count': len(parsed.get('plugins', [])) if parsed else 0,
            'submit_pr_url': submit_pr_url,
            'repository_url': repository_url,
            'registry_repository': repo,
            'registry_branch': branch,
        }

    def _reconcile_items(self, sources: list[dict], states: dict[str, dict], config: dict) -> tuple[list[dict], list[str]]:
        installed_map = {row['name']: row for row in self.runtime.registry.installed_catalog()}
        git_sources = plugin_git.load_sources(self.store)
        git_mirror = config['git_mirror']

        items: list[dict] = []
        seen_ids: set[str] = set()
        tag_set: set[str] = set()

        for source in sources:
            if not source['enabled']:
                continue
            state = states[source['id']]
            parsed = state.get('parsed')
            if not parsed:
                continue
            registry = parsed.get('registry') or {}
            submit_pr_url = registry.get('submit_pr_url') or source.get('submit_pr_url', '')
            for plugin in parsed.get('plugins', []):
                plugin_id = plugin['id']
                if plugin_id in seen_ids:
                    continue
                seen_ids.add(plugin_id)
                tag_set.update(plugin.get('tags', []))

                installed_row = installed_map.get(plugin_id)
                git_record = git_sources.get(plugin_id) if isinstance(git_sources.get(plugin_id), dict) else None
                bound = plugin_git.public_marketplace(git_record) if git_record else None
                bound_here = bool(bound and bound['source_id'] == source['id'])
                bound_elsewhere = bool(bound and bound['source_id'] != source['id'])
                repo_matches = bool(
                    git_record
                    and normalize_repo_key(git_record.get('url', ''), git_mirror)
                    == normalize_repo_key(plugin['repo'])
                )
                compatible, compat_reason = check_compatibility(plugin.get('requires_sakubot', ''))
                mirror_repo = rewrite_git_url(plugin['repo'], git_mirror)
                items.append({
                    **plugin,
                    'source_id': source['id'],
                    'source_name': source['name'],
                    'submit_pr_url': submit_pr_url,
                    'mirror_repo': mirror_repo if mirror_repo != plugin['repo'] else '',
                    'compatible': compatible,
                    'compatibility_reason': compat_reason,
                    'installed': installed_row is not None,
                    'installed_version': installed_row.get('version', '') if installed_row else '',
                    'installed_builtin': bool(installed_row.get('builtin')) if installed_row else False,
                    'installed_preinstalled': bool(installed_row.get('preinstalled')) if installed_row else False,
                    'installed_loaded': bool(installed_row.get('loaded')) if installed_row else False,
                    'installed_state': installed_row.get('state', '') if installed_row else '',
                    'installed_has_git': git_record is not None,
                    'installed_commit': str(git_record.get('commit') or '') if git_record else '',
                    'installed_repo_matches': repo_matches,
                    'installed_marketplace_bound': bool(bound),
                    'installed_marketplace_source_id': bound['source_id'] if bound else '',
                    'installed_marketplace_source_name': (
                        self.source_name(bound['source_id'], bound['source_name']) if bound else ''
                    ),
                    'update_available': _has_update(
                        plugin,
                        installed_row,
                        git_record,
                        repo_matches,
                        marketplace_bound_here=bound_here,
                        marketplace_bound_elsewhere=bound_elsewhere,
                    ),
                })

        return items, sorted(tag_set)

    async def snapshot(self, *, refresh: bool = False, source_id: str = '') -> dict:
        config = self._load_config()
        sources = config['sources']
        if source_id and not any(item['id'] == source_id for item in sources):
            raise ValueError('市场源不存在')

        tasks = [
            self._fetch_source(
                source,
                config,
                force=refresh and (not source_id or source['id'] == source_id),
            )
            for source in sources
        ]
        results = await asyncio.gather(*tasks)
        states = {source['id']: result for source, result in zip(sources, results)}
        items, tags = self._reconcile_items(sources, states, config)

        return {
            'sakubot_version': __version__,
            'categories': list(CATEGORIES),
            'sources': [self._source_projection(source, states[source['id']]) for source in sources],
            'settings': {
                'raw_mirror': config['raw_mirror'],
                'git_mirror': config['git_mirror'],
                'github_token_configured': bool(config['github_token']),
            },
            'items': items,
            'tags': tags,
            'default_repository': default_repository(),
        }

    async def update_settings(self, payload: object) -> dict:
        if not isinstance(payload, dict):
            raise ValueError('市场配置须为对象')
        previous = self._load_config()

        raw_sources = payload.get('sources')
        if raw_sources is None:
            sources = previous['sources']
        else:
            if not isinstance(raw_sources, list) or not raw_sources:
                raise ValueError('至少保留一个市场源')
            if len(raw_sources) > MAX_SOURCES:
                raise ValueError(f'市场源数量不能超过 {MAX_SOURCES} 个')
            sources = []
            seen = set()
            for entry in raw_sources:
                cleaned = validate_source(entry)
                if cleaned['id'] in seen:
                    raise ValueError(f'市场源 ID 重复：{cleaned["id"]}')
                seen.add(cleaned['id'])
                sources.append(cleaned)
            if not any(item['id'] == DEFAULT_SOURCE_ID for item in sources):
                raise ValueError('官方默认市场源不能删除，可改为停用或修改仓库地址')

        raw_mirror = (
            validate_mirror(payload.get('raw_mirror'), 'Raw 索引镜像')
            if 'raw_mirror' in payload
            else previous['raw_mirror']
        )
        git_mirror = (
            validate_mirror(payload.get('git_mirror'), 'Git 克隆镜像')
            if 'git_mirror' in payload
            else previous['git_mirror']
        )

        token = previous['github_token']
        if payload.get('clear_github_token') is True:
            token = ''
        elif 'github_token' in payload:
            raw_token = payload.get('github_token')
            if not isinstance(raw_token, str):
                raise ValueError('GitHub Token 无效')
            raw_token = raw_token.strip()
            if raw_token:
                if len(raw_token) > 500 or _has_control(raw_token) or any(ch.isspace() for ch in raw_token):
                    raise ValueError('GitHub Token 格式无效')
                token = raw_token

        next_config = {
            'sources': sources,
            'raw_mirror': raw_mirror,
            'git_mirror': git_mirror,
            'github_token': token,
        }
        self.store.kv_set(CONFIG_KEY, next_config)

        # Invalidate memory cache and prune removed sources from KV cache.
        valid_ids = {item['id'] for item in sources}
        self._memory.clear()
        kv_cache = self._load_kv_cache()
        pruned = {key: value for key, value in kv_cache.items() if key in valid_ids}
        # Drop cached ETag/content if a source's effective fetch URL changed.
        for source in sources:
            entry = pruned.get(source['id'])
            if isinstance(entry, dict):
                fetch_url, _ = resolve_index_url(source, raw_mirror)
                if entry.get('fetch_url') != fetch_url:
                    pruned.pop(source['id'], None)
        self._save_kv_cache(pruned)

        self.store.log('info', 'marketplace', 'marketplace.settings.updated', data={
            'sources': len(sources),
            'raw_mirror_configured': bool(raw_mirror),
            'git_mirror_configured': bool(git_mirror),
            'github_token_configured': bool(token),
        })
        return await self.snapshot(refresh=False)

    def source_name(self, source_id: str, fallback: str = '') -> str:
        config = self._load_config()
        source = next((item for item in config['sources'] if item['id'] == source_id), None)
        if source:
            return source['name']
        return fallback or source_id

    async def resolve_plugin_update(self, binding: dict, *, refresh: bool = True) -> dict:
        if not isinstance(binding, dict):
            raise ValueError('市场绑定信息无效')
        source_id = str(binding.get('source_id') or '').strip()
        plugin_id = str(binding.get('plugin_id') or '').strip()
        if not source_id or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ValueError('市场绑定信息无效')

        config = self._load_config()
        source = next((item for item in config['sources'] if item['id'] == source_id), None)
        if not source:
            raise ValueError(f'绑定的市场源（{source_id}）不存在，请重新配置市场源或先解除市场绑定')
        if not source['enabled']:
            raise ValueError(f'绑定的市场源「{source["name"]}」已停用，请先启用该市场源或解除市场绑定')

        state = await self._fetch_source(source, config, force=refresh)
        parsed = state.get('parsed')
        if state.get('status') != 'ok' or not parsed:
            raise ValueError(f'无法从市场源「{source["name"]}」检查更新：{state.get("error") or "市场索引不可用"}')

        entry = next((item for item in parsed.get('plugins', []) if item['id'] == plugin_id), None)
        if not entry:
            raise ValueError(f'插件 {plugin_id} 已不在市场源「{source["name"]}」中，如需继续从仓库更新请先解除市场绑定')

        target_commit = str(entry.get('commit') or entry.get('latest_commit') or '').strip().lower()
        if not plugin_git.HEX_REF.fullmatch(target_commit):
            raise ValueError(f'市场源「{source["name"]}」中插件 {plugin_id} 缺少有效的 commit 编号')

        compatible, reason = check_compatibility(entry.get('requires_sakubot', ''))
        if not compatible:
            raise ValueError(reason)

        base_repo = _safe_plugin_repo(entry['repo'], allow_file_repo=self._allow_file_repo)
        use_mirror = bool(binding.get('use_mirror'))
        if use_mirror and config['git_mirror']:
            clone_url = plugin_git.validate_url(rewrite_git_url(base_repo, config['git_mirror']))
            if urlsplit(clone_url).scheme.lower() not in ('https', 'http'):
                raise ValueError('Git 镜像地址仅支持 http(s)://')
        else:
            clone_url = base_repo

        return {
            'url': clone_url,
            'ref': target_commit,
            'ref_kind': 'commit',
            'subdir': entry.get('subdir', ''),
            'commit': target_commit,
            'marketplace': {
                'source_id': source['id'],
                'source_name': source['name'],
                'plugin_id': plugin_id,
                'use_mirror': use_mirror,
                'version': entry.get('version', ''),
                'updated_at': entry.get('updated_at', ''),
                'verified': bool(entry.get('verified')),
            },
        }

    async def install(self, source_id: str, plugin_id: str, *, enable: bool = False, use_mirror: bool = False) -> dict:
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError('请指定市场源')
        if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ValueError('插件 ID 无效')
        if type(enable) is not bool or type(use_mirror) is not bool:
            raise ValueError('安装参数无效')

        config = self._load_config()
        source = next((item for item in config['sources'] if item['id'] == source_id and item['enabled']), None)
        if not source:
            raise ValueError('指定的市场源不存在或已停用')

        state = await self._fetch_source(source, config, force=False)
        parsed = state.get('parsed')
        if not parsed:
            raise ValueError(state.get('error') or '无法获取市场索引，请先刷新')
        entry = next((item for item in parsed.get('plugins', []) if item['id'] == plugin_id), None)
        if not entry:
            raise ValueError(f'市场源中未找到插件：{plugin_id}')

        installed_names = {row['name'] for row in self.runtime.registry.installed_catalog()}
        plugin_dir = self.runtime.config.root / 'plugins' / plugin_id
        if (plugin_id in installed_names or plugin_dir.exists() or plugin_dir.is_symlink()
                or plugin_dir.with_suffix('.py').exists() or plugin_dir.with_suffix('.py').is_symlink()):
            raise ValueError('同名插件已存在')

        compatible, reason = check_compatibility(entry.get('requires_sakubot', ''))
        if not compatible:
            raise ValueError(reason)

        target_commit = str(entry.get('commit') or entry.get('latest_commit') or '').strip().lower()
        if not plugin_git.HEX_REF.fullmatch(target_commit):
            raise ValueError('该市场插件缺少有效的 commit 编号，请刷新市场索引后重试')

        base_repo = _safe_plugin_repo(entry['repo'], allow_file_repo=self._allow_file_repo)
        effective_mirror = bool(use_mirror and config['git_mirror'])
        if effective_mirror:
            clone_url = plugin_git.validate_url(rewrite_git_url(base_repo, config['git_mirror']))
            if urlsplit(clone_url).scheme.lower() not in ('https', 'http'):
                raise ValueError('Git 镜像地址仅支持 http(s)://')
        else:
            clone_url = base_repo

        return self.runtime.control.submit('plugin.git_install', {
            'url': clone_url,
            'ref': target_commit,
            'subdir': entry.get('subdir', ''),
            'enable': enable,
            'marketplace': {
                'source_id': source['id'],
                'source_name': source['name'],
                'plugin_id': plugin_id,
                'use_mirror': effective_mirror,
            },
        })
