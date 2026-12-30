import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header

from sakubot import __version__
from sakubot.auth import require_admin
from sakubot.config import Config
from sakubot.console_api import register_console_api
from sakubot.control.git_sources import describe as describe_git_source
from sakubot.control.service import Control
from sakubot.marketplace_api import register_marketplace_api
from sakubot.plugin_git import load_sources, save_sources
from sakubot.plugin_marketplace import (
    CONFIG_KEY,
    FAILURE_TTL,
    SUCCESS_TTL,
    PluginMarketplace,
    normalize_repo_key,
    parse_index_payload,
    resolve_index_url,
    rewrite_git_url,
    validate_mirror,
)
from sakubot.store import Store


REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_ROOT = REPO_ROOT / 'marketplace-template'


def _load_template_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, 'init', '-q', '-b', 'main')
    git(path, 'config', 'user.email', 'test@example.com')
    git(path, 'config', 'user.name', 'Test Author')
    return path


def commit_all(repo: Path, message: str = 'init') -> str:
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', message)
    return git(repo, 'rev-parse', 'HEAD')


def write_plugin(
    folder: Path,
    name: str = 'demo_plugin',
    version: str = '1.0.0',
    *,
    label: str = 'Demo Plugin',
    icon: str | None = None,
    summary: str | None = None,
    category: str | None = None,
    tags: list[str] | None = None,
    author: object = None,
    license_name: str | None = None,
    readme: str | None = None,
    license_file: str | None = None,
    requires_sakubot: str = '>=1.0.0',
    requirements: str | None = None,
    prebuilt: bool = False,
    source_web: bool = False,
    export_extension: bool = True,
    syntax_error: bool = False,
    docstring: str | None = None,
):
    folder.mkdir(parents=True, exist_ok=True)
    if syntax_error:
        init_body = 'def broken(:\n    pass\n'
    elif export_extension:
        doc_line = f'{docstring!r}\n' if docstring else ''
        init_body = (
            f'{doc_line}'
            'from sakubot.plugin import Plugin\n'
            'class Extension(Plugin):\n'
            f'    name = {name!r}\n'
        )
    else:
        init_body = 'VALUE = 1\n'
    (folder / '__init__.py').write_text(init_body, encoding='utf-8')
    manifest: dict = {'name': name, 'label': label, 'version': version}
    if icon is not None:
        manifest['icon'] = icon
    if summary is not None:
        manifest['summary'] = summary
    if category is not None:
        manifest['category'] = category
    if tags is not None:
        manifest['tags'] = tags
    if author is not None:
        manifest['author'] = author
    if license_name is not None:
        manifest['license'] = license_name
    if requires_sakubot:
        manifest['requires'] = {'sakubot': requires_sakubot}
    (folder / 'plugin.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    if readme is not None:
        (folder / 'README.md').write_text(readme, encoding='utf-8')
    if license_file is not None:
        (folder / 'LICENSE').write_text(license_file, encoding='utf-8')
    if requirements is not None:
        (folder / 'requirements.txt').write_text(requirements, encoding='utf-8')
    if source_web:
        web = folder / 'web'
        (web / 'src').mkdir(parents=True, exist_ok=True)
        (web / 'index.html').write_text('<!doctype html><html></html>', encoding='utf-8')
    if prebuilt:
        dist = folder / 'web' / 'dist'
        dist.mkdir(parents=True, exist_ok=True)
        (dist / 'index.html').write_text('<!doctype html><html></html>', encoding='utf-8')


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeRegistry:
    def __init__(self, runtime):
        self.runtime = runtime
        self.loaded_ids = set()
        self.errors = {}
        self.revision = 'rev-0'
        self.inflight = {}

    def loaded(self, identifier):
        return identifier in self.loaded_ids

    async def enable(self, identifier, start=False):
        self.loaded_ids.add(identifier)

    async def disable(self, identifier):
        self.loaded_ids.discard(identifier)

    def installed_catalog(self):
        rows = []
        root = self.runtime.config.root / 'plugins'
        if not root.is_dir():
            return rows
        sources = load_sources(self.runtime.store)
        for path in sorted(root.iterdir()):
            name = path.name if path.is_dir() else path.stem
            if not path.is_dir() or name.startswith('.') or not (path / '__init__.py').is_file():
                continue
            try:
                metadata = json.loads((path / 'plugin.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                metadata = {}
            row = {
                'name': name,
                'label': metadata.get('label', name),
                'version': metadata.get('version', ''),
                'builtin': False,
                'preinstalled': False,
                'loaded': name in self.loaded_ids,
                'state': 'enabled' if name in self.loaded_ids else 'disabled',
            }
            if name in sources:
                row['source'] = describe_git_source(name, sources[name], runtime=self.runtime)
            rows.append(row)
        return rows


def make_index(plugins: list[dict], *, repo: str = 'sakulin2025/sakubot-marketplace', branch: str = 'main') -> dict:
    return {
        'schema_version': 1,
        'registry': {
            'name': 'Test Marketplace',
            'repository': repo,
            'branch': branch,
            'homepage': f'https://github.com/{repo}',
            'submit_pr_url': f'https://github.com/{repo}/new/{branch}/plugins',
        },
        'generated_at': '2026-12-30T00:00:00Z',
        'plugins': plugins,
    }


def sample_entry(
    plugin_id: str = 'demo_plugin',
    *,
    repo: str = 'https://github.com/example/sbp-demo_plugin.git',
    version: str = '1.2.0',
    requires_sakubot: str = '>=1.0.0',
    commit: str = 'a' * 40,
    latest_commit: str | None = None,
    verified: bool = True,
    **overrides,
) -> dict:
    effective_commit = commit if latest_commit is None else latest_commit
    entry = {
        'id': plugin_id,
        'name': '演示插件',
        'summary': '用于测试的市场插件',
        'author': {'name': 'tester', 'github': 'tester', 'url': 'https://github.com/tester'},
        'repo': repo,
        'commit': effective_commit,
        'ref': '',
        'subdir': '',
        'homepage': repo[:-4] if repo.endswith('.git') else repo,
        'category': 'utility',
        'tags': ['demo', 'test'],
        'icon': 'plugins',
        'license': 'MPL-2.0',
        'verified': verified,
        'version': version,
        'requires_sakubot': requires_sakubot,
        'page_mode': 'none',
        'dependencies': [],
        'latest_commit': effective_commit,
        'updated_at': '2026-12-30T00:00:00Z',
        'stars': 7,
    }
    entry.update(overrides)
    return entry


class MarketplaceTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = _load_template_module(
            'sakubot_mkt_validator', TEMPLATE_ROOT / 'scripts' / 'validate_submission.py'
        )
        cls.builder = _load_template_module(
            'sakubot_mkt_builder', TEMPLATE_ROOT / 'scripts' / 'build_index.py'
        )

    def test_bundled_template_passes_static_validation_and_index_check(self):
        self.assertEqual(self.validator.main(['--root', str(TEMPLATE_ROOT), '--all', '--skip-remote']), 0)
        self.assertEqual(self.builder.main(['--root', str(TEMPLATE_ROOT), '--offline', '--check']), 0)
        for file in sorted((TEMPLATE_ROOT / 'plugins').glob('*.json')):
            raw = json.loads(file.read_text(encoding='utf-8'))
            self.assertLessEqual(set(raw), {'repo', 'commit', 'subdir'})
            self.assertTrue(self.validator.HEX_REF_RE.fullmatch(raw['commit']))
        index_data = json.loads((TEMPLATE_ROOT / 'index.json').read_text(encoding='utf-8'))
        ids = {item['id'] for item in index_data['plugins']}
        self.assertEqual(len(ids), 9)
        self.assertIn('minecraft_status', ids)
        self.assertIn('qq', ids)
        self.assertTrue(all(item['verified'] for item in index_data['plugins']))
        self.assertTrue(all(item['commit'] == item['latest_commit'] and item['commit'] for item in index_data['plugins']))

    def test_submission_schema_requires_commit_and_rejects_manual_metadata(self):
        sha = 'a' * 40
        base = {
            'repo': 'https://github.com/alice/sbp-demo_ok.git',
            'commit': sha.upper(),
        }
        valid = self.validator.validate_submission_data(base, expected_id='demo_ok')
        self.assertEqual(valid, {
            'id': 'demo_ok',
            'repo': 'https://github.com/alice/sbp-demo_ok.git',
            'commit': sha,
            'subdir': '',
        })

        # Rejects ref, short commit, missing commit, and hand-authored metadata fields
        with self.assertRaisesRegex(self.validator.ValidationError, 'commit'):
            self.validator.validate_submission_data({**base, 'ref': 'main'}, expected_id='demo_ok')
        with self.assertRaisesRegex(self.validator.ValidationError, 'commit'):
            self.validator.validate_submission_data({'repo': base['repo'], 'commit': 'abc1234'}, expected_id='demo_ok')
        with self.assertRaisesRegex(self.validator.ValidationError, '缺少必填字段'):
            self.validator.validate_submission_data({'repo': base['repo']}, expected_id='demo_ok')
        for forbidden_key, val in (
            ('name', 'Demo'),
            ('summary', 'Manual summary'),
            ('icon', 'chat'),
            ('author', {'name': 'alice'}),
            ('category', 'utility'),
            ('verified', True),
        ):
            with self.assertRaisesRegex(self.validator.ValidationError, '自动获取'):
                self.validator.validate_submission_data({**base, forbidden_key: val}, expected_id='demo_ok')
        for reserved in ('memory', 'office', 'pdf', 'affect'):
            with self.assertRaises(self.validator.ValidationError):
                self.validator.validate_submission_data(base, expected_id=reserved)
        with self.assertRaises(self.validator.ValidationError):
            self.validator.validate_submission_data({**base, 'repo': 'file:///tmp/repo'}, expected_id='demo_ok')
        with self.assertRaises(self.validator.ValidationError):
            self.validator.validate_submission_data(
                {**base, 'repo': 'https://user:pass@github.com/alice/sbp-demo_ok.git'}, expected_id='demo_ok'
            )

    def test_remote_inspection_pins_commit_and_auto_extracts_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plugin_repo = init_repo(base / 'sbp-hello_mkt')
            write_plugin(
                plugin_repo,
                name='hello_mkt',
                version='1.3.0',
                label='Hello Market',
                icon='chat',
                category='productivity',
                tags=['Demo', 'Tool'],
                requires_sakubot='>=1.0.0',
                requirements='httpx>=0.27\n',
                readme='# Hello Market\n\nAuto-extracted **summary** with `plugin_data` preserved.\n',
                license_file='MIT License\n\nPermission is hereby granted, free of charge...',
                prebuilt=True,
            )
            commit_v1 = commit_all(plugin_repo, 'v1 pinned commit')

            # Push a newer unreviewed commit to main that MUST NOT be used by the marketplace
            write_plugin(
                plugin_repo,
                name='hello_mkt',
                version='9.9.9',
                label='Unreviewed Head',
                icon='moon',
                summary='Should not appear',
                requires_sakubot='>=1.0.0',
                prebuilt=True,
            )
            commit_all(plugin_repo, 'v9 unreviewed')

            registry_dir = base / 'registry'
            (registry_dir / 'plugins').mkdir(parents=True)
            (registry_dir / 'registry.json').write_text(
                json.dumps({'name': 'Local Market', 'repository': 'owner/mkt', 'branch': 'main'}),
                encoding='utf-8',
            )
            (registry_dir / 'verified.json').write_text(json.dumps(['hello_mkt']), encoding='utf-8')
            (registry_dir / 'plugins' / 'hello_mkt.json').write_text(
                json.dumps({
                    'repo': plugin_repo.as_uri(),
                    'commit': commit_v1,
                }),
                encoding='utf-8',
            )

            self.assertEqual(
                self.validator.main(['--root', str(registry_dir), '--all', '--allow-file-repo']),
                0,
            )
            index_data = self.builder.build_index(
                registry_dir, offline=False, allow_file_repo=True, fetch_stars=False
            )
            self.assertEqual(len(index_data['plugins']), 1)
            item = index_data['plugins'][0]
            self.assertEqual(item['id'], 'hello_mkt')
            self.assertEqual(item['name'], 'Hello Market')
            self.assertEqual(item['icon'], 'chat')
            self.assertEqual(item['summary'], 'Auto-extracted summary with plugin_data preserved.')
            self.assertEqual(item['category'], 'productivity')
            self.assertEqual(item['tags'], ['demo', 'tool'])
            self.assertEqual(item['license'], 'MIT')
            self.assertEqual(item['author']['name'], 'Test Author')
            self.assertTrue(item['verified'])
            self.assertEqual(item['version'], '1.3.0')
            self.assertEqual(item['requires_sakubot'], '>=1.0.0')
            self.assertEqual(item['page_mode'], 'prebuilt')
            self.assertEqual(item['dependencies'], ['httpx>=0.27'])
            self.assertEqual(item['commit'], commit_v1)
            self.assertEqual(item['latest_commit'], commit_v1)
            self.assertEqual(item['ref'], '')

            # Reject broken packages: syntax error, missing Extension, symlink, bad requirement URL
            bad_cases = [
                ('bad_syntax', dict(syntax_error=True)),
                ('no_ext', dict(export_extension=False)),
                ('bad_req', dict(requirements='pkg @ https://example.com/pkg.whl\n')),
            ]
            for cid, kwargs in bad_cases:
                bad_repo = init_repo(base / cid)
                write_plugin(bad_repo, name=cid, **kwargs)
                bad_sha = commit_all(bad_repo)
                with self.assertRaises(self.validator.ValidationError):
                    self.validator.inspect_remote_plugin(
                        {'id': cid, 'repo': bad_repo.as_uri(), 'commit': bad_sha, 'subdir': ''},
                        allow_file_repo=True,
                    )

            symlink_repo = init_repo(base / 'sym_plugin')
            write_plugin(symlink_repo, name='sym_plugin')
            try:
                (symlink_repo / 'escape.txt').symlink_to('/etc/hosts')
            except OSError:
                symlink_supported = False
            else:
                symlink_supported = True
            if symlink_supported:
                sym_sha = commit_all(symlink_repo)
                with self.assertRaises(self.validator.ValidationError):
                    self.validator.inspect_remote_plugin(
                        {'id': 'sym_plugin', 'repo': symlink_repo.as_uri(), 'commit': sym_sha, 'subdir': ''},
                        allow_file_repo=True,
                    )


class PluginMarketplaceServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_root = Path(self.tmp.name) / 'data'
        self.env_patch = patch.dict(os.environ, {'SAKUBOT_DATA': str(self.data_root)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.config = Config()
        self.store = Store(self.config.root)
        self.addCleanup(self.store.db.close)
        self.runtime = SimpleNamespace(
            config=self.config,
            store=self.store,
            current_run=None,
            error='',
            sources_started=False,
            agent_jobs={},
            agents=SimpleNamespace(instances={}),
            model=SimpleNamespace(settings=self.config.settings),
        )
        self.runtime.registry = FakeRegistry(self.runtime)
        self.runtime.control = Control(self.runtime)
        self.clock = Clock()

    def test_url_and_mirror_helpers_enforce_token_host_isolation(self):
        gh_source = {
            'id': 'official',
            'kind': 'github',
            'repository': 'sakulin2025/sakubot-marketplace',
            'branch': 'main',
            'path': 'index.json',
            'url': '',
        }
        url, allow_token = resolve_index_url(gh_source)
        self.assertEqual(url, 'https://raw.githubusercontent.com/sakulin2025/sakubot-marketplace/main/index.json')
        self.assertTrue(allow_token)

        mirrored, allow_token = resolve_index_url(gh_source, 'https://gh-proxy.com/')
        self.assertEqual(
            mirrored,
            'https://gh-proxy.com/https://raw.githubusercontent.com/sakulin2025/sakubot-marketplace/main/index.json',
        )
        self.assertFalse(allow_token)

        templated, allow_token = resolve_index_url(
            gh_source, 'https://cdn.jsdelivr.net/gh/{owner}/{repo}@{branch}/{path}'
        )
        self.assertEqual(
            templated,
            'https://cdn.jsdelivr.net/gh/sakulin2025/sakubot-marketplace@main/index.json',
        )
        self.assertFalse(allow_token)

        self.assertEqual(
            rewrite_git_url('https://github.com/sakulin2025/sbp-qq.git', 'https://gh-proxy.com/'),
            'https://gh-proxy.com/https://github.com/sakulin2025/sbp-qq.git',
        )
        self.assertEqual(
            rewrite_git_url('https://gitlab.com/team/plugin.git', 'https://gh-proxy.com/'),
            'https://gitlab.com/team/plugin.git',
        )
        self.assertEqual(
            normalize_repo_key(
                'https://gh-proxy.com/https://github.com/Sakulin2025/sbp-qq.git',
                'https://gh-proxy.com/',
            ),
            normalize_repo_key('https://github.com/sakulin2025/sbp-qq'),
        )
        with self.assertRaises(ValueError):
            validate_mirror('https://mirror.example.com/{unknown}', '镜像')
        with self.assertRaises(ValueError):
            validate_mirror('ftp://mirror.example.com/', '镜像')

    def test_parse_index_sanitizes_malformed_and_unsafe_entries(self):
        source = {'id': 'official', 'name': '官方', 'repository': 'sakulin2025/sakubot-marketplace', 'branch': 'main'}
        payload = make_index([
            sample_entry('valid_one'),
            sample_entry('file_attack', repo='file:///etc/passwd'),
            sample_entry('memory'),  # reserved system ID
            sample_entry('xss_link', homepage='javascript:alert(1)'),
        ])
        parsed = parse_index_payload(payload, source)
        ids = [item['id'] for item in parsed['plugins']]
        self.assertEqual(ids, ['valid_one', 'xss_link'])
        self.assertEqual(parsed['skipped'], 2)
        xss_item = next(item for item in parsed['plugins'] if item['id'] == 'xss_link')
        self.assertTrue(xss_item['homepage'].startswith('https://'))

    async def test_caching_etag_304_and_stale_fallback(self):
        calls = []
        mode = {'state': 'ok', 'etag': '"v1"', 'version': '1.0.0'}

        async def fake_fetch(url, *, etag='', token=''):
            calls.append({'url': url, 'etag': etag, 'token': token})
            if mode['state'] == '304':
                return {'status': 304, 'etag': mode['etag']}
            if mode['state'] == 'error':
                raise RuntimeError('网络不可达')
            return {
                'status': 200,
                'etag': mode['etag'],
                'data': make_index([sample_entry('demo_plugin', version=mode['version'])]),
            }

        mkt = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        first = await mkt.snapshot()
        self.assertEqual(len(calls), 1)
        self.assertEqual(first['sources'][0]['status'], 'ok')
        self.assertEqual(first['items'][0]['version'], '1.0.0')

        # Within TTL -> served from memory without refetching
        self.clock.now += SUCCESS_TTL - 5
        await mkt.snapshot()
        self.assertEqual(len(calls), 1)

        # Force refresh -> sends ETag, handles 304 Not Modified cleanly
        mode['state'] = '304'
        refreshed = await mkt.snapshot(refresh=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]['etag'], '"v1"')
        self.assertEqual(refreshed['sources'][0]['status'], 'ok')
        self.assertEqual(refreshed['items'][0]['version'], '1.0.0')

        # Network outage after TTL -> falls back to SQLite KV cache with stale status
        mode['state'] = 'error'
        self.clock.now += SUCCESS_TTL + 1
        stale = await mkt.snapshot()
        self.assertEqual(stale['sources'][0]['status'], 'stale')
        self.assertIn('网络不可达', stale['sources'][0]['error'])
        self.assertEqual(len(stale['items']), 1)

        # Backoff during FAILURE_TTL avoids hammering failing upstream
        self.clock.now += FAILURE_TTL - 10
        await mkt.snapshot()
        self.assertEqual(len(calls), 3)

    async def test_settings_token_security_and_multi_source_dedup(self):
        received_tokens = []

        async def fake_fetch(url, *, etag='', token=''):
            received_tokens.append((url, token))
            if 'custom.example.com' in url:
                return {
                    'status': 200,
                    'etag': '',
                    'data': make_index([
                        sample_entry('shared_plugin', name='来自自定义源'),
                        sample_entry('custom_only', name='自定义专属'),
                    ], repo='custom/mkt'),
                }
            return {
                'status': 200,
                'etag': '',
                'data': make_index([sample_entry('shared_plugin', name='来自官方源')]),
            }

        mkt = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        snap = await mkt.update_settings({
            'sources': [
                {
                    'id': 'official',
                    'name': '官方市场',
                    'kind': 'github',
                    'repository': 'sakulin2025/sakubot-marketplace',
                    'branch': 'main',
                    'path': 'index.json',
                    'enabled': True,
                    'builtin': True,
                },
                {
                    'id': 'custom',
                    'name': '社区扩展源',
                    'kind': 'url',
                    'url': 'https://custom.example.com/index.json',
                    'enabled': True,
                },
            ],
            'github_token': 'ghp_secret_token_value',
            'raw_mirror': '',
            'git_mirror': 'https://gh-proxy.com/',
        })

        self.assertTrue(snap['settings']['github_token_configured'])
        self.assertNotIn('ghp_secret_token_value', json.dumps(snap))
        by_url = dict(received_tokens)
        self.assertEqual(
            by_url['https://raw.githubusercontent.com/sakulin2025/sakubot-marketplace/main/index.json'],
            'ghp_secret_token_value',
        )
        self.assertEqual(by_url['https://custom.example.com/index.json'], '')

        by_id = {item['id']: item for item in snap['items']}
        self.assertEqual(by_id['shared_plugin']['name'], '来自官方源')
        self.assertIn('custom_only', by_id)

        received_tokens.clear()
        snap2 = await mkt.update_settings({'raw_mirror': 'https://gh-proxy.com/', 'github_token': ''})
        self.assertTrue(snap2['settings']['github_token_configured'])
        self.assertEqual(self.store.kv_get(CONFIG_KEY)['github_token'], 'ghp_secret_token_value')
        self.assertTrue(all(token == '' for _, token in received_tokens))

        snap3 = await mkt.update_settings({'clear_github_token': True})
        self.assertFalse(snap3['settings']['github_token_configured'])
        self.assertEqual(self.store.kv_get(CONFIG_KEY)['github_token'], '')

        with self.assertRaises(ValueError):
            await mkt.update_settings({
                'sources': [{'id': 'only_custom', 'name': 'X', 'kind': 'url', 'url': 'https://a.example/i.json'}]
            })

    async def test_marketplace_binding_checks_marketplace_commit_and_supports_unbind(self):
        plugin_repo = init_repo(Path(self.tmp.name) / 'sbp-local_mkt')
        write_plugin(plugin_repo, name='local_mkt', version='1.0.0', requires_sakubot='>=1.0.0')
        commit_v1 = commit_all(plugin_repo, 'v1')

        write_plugin(plugin_repo, name='local_mkt', version='1.1.0', requires_sakubot='>=1.0.0')
        commit_v2 = commit_all(plugin_repo, 'v2')

        # Unreviewed repo HEAD ahead of marketplace
        write_plugin(plugin_repo, name='local_mkt', version='2.0.0', requires_sakubot='>=1.0.0')
        commit_v3 = commit_all(plugin_repo, 'v3 unreviewed')

        market_state = {
            'commit': commit_v1,
            'version': '1.0.0',
            'listed': True,
            'error': False,
        }

        async def fake_fetch(url, *, etag='', token=''):
            if market_state['error']:
                raise RuntimeError('市场源暂不可达')
            plugins = []
            if market_state['listed']:
                plugins.append(sample_entry(
                    'local_mkt',
                    repo=plugin_repo.as_uri(),
                    version=market_state['version'],
                    requires_sakubot='>=1.0.0',
                    commit=market_state['commit'],
                ))
            plugins.append(sample_entry('future_only', version='2.0.0', requires_sakubot='>=99.0.0'))
            return {'status': 200, 'etag': '', 'data': make_index(plugins)}

        mkt = PluginMarketplace(
            self.runtime, fetcher=fake_fetch, clock=self.clock, allow_file_repo=True
        )
        self.runtime.marketplace = mkt

        snap = await mkt.snapshot()
        items = {item['id']: item for item in snap['items']}
        self.assertTrue(items['local_mkt']['compatible'])
        self.assertFalse(items['local_mkt']['installed'])
        self.assertFalse(items['future_only']['compatible'])
        self.assertIn(__version__, items['future_only']['compatibility_reason'])

        with self.assertRaises(ValueError):
            await mkt.install('official', 'future_only')

        # Install from marketplace -> pins commit_v1 (NOT repo HEAD commit_v3!) and records marketplace binding
        receipt = await mkt.install('official', 'local_mkt', enable=True)
        op = self.runtime.control.operations.get(receipt['operation_id'], private=True)
        self.assertEqual(op['action'], 'plugin.git_install')
        self.assertEqual(op['payload']['ref'], commit_v1)
        self.assertEqual(op['payload']['marketplace']['source_id'], 'official')
        result = await self.runtime.control.execute(op)
        self.assertEqual(result['name'], 'local_mkt')
        self.assertEqual(result['commit'], commit_v1)
        self.assertEqual(result['ref_kind'], 'commit')
        self.assertEqual(result['source']['active'], 'marketplace')
        self.assertEqual(result['source']['marketplace']['source_id'], 'official')
        self.assertTrue(result['enabled'])

        # Installed version on disk is v1 (not repo HEAD v3)
        installed_manifest = json.loads((self.config.root / 'plugins' / 'local_mkt' / 'plugin.json').read_text())
        self.assertEqual(installed_manifest['version'], '1.0.0')

        # Duplicate install is rejected
        with self.assertRaises(ValueError):
            await mkt.install('official', 'local_mkt')

        # Check update goes to MARKETPLACE (still at v1) -> ignores unreviewed v2/v3 on repo main!
        check_v1 = await self.runtime.control.plugins.check_git('local_mkt')
        self.assertEqual(check_v1['relation'], 'same')
        self.assertEqual(check_v1['remote_commit'], commit_v1)
        self.assertFalse(check_v1['update_available'])
        self.assertEqual(check_v1['source']['active'], 'marketplace')
        self.assertEqual(check_v1['marketplace']['source_id'], 'official')

        # Cannot switch repo/branch directly while still bound to marketplace
        with self.assertRaisesRegex(ValueError, '解除市场绑定'):
            await self.runtime.control.plugins.check_git(
                'local_mkt', {'mode': 'custom', 'url': plugin_repo.as_uri(), 'ref': 'main'}
            )

        # Marketplace advances to commit_v2 (still behind repo HEAD commit_v3)
        market_state['commit'] = commit_v2
        market_state['version'] = '1.1.0'

        refreshed_snap = await mkt.snapshot(refresh=True)
        mkt_item = next(item for item in refreshed_snap['items'] if item['id'] == 'local_mkt')
        self.assertTrue(mkt_item['installed_marketplace_bound'])
        self.assertEqual(mkt_item['installed_marketplace_source_id'], 'official')
        self.assertTrue(mkt_item['update_available'])

        # git_check fetches commit_v2 from marketplace and verifies it against repo
        check_v2 = await self.runtime.control.plugins.check_git('local_mkt')
        self.assertEqual(check_v2['relation'], 'ahead')
        self.assertEqual(check_v2['ahead'], 1)
        self.assertEqual(check_v2['behind'], 0)
        self.assertEqual(check_v2['remote_commit'], commit_v2)
        self.assertTrue(check_v2['update_available'])

        # git_update pulls EXACTLY commit_v2 (1.1.0), NOT repo HEAD commit_v3 (2.0.0)
        updated = await self.runtime.control.plugins.update_git(
            'local_mkt', check_token=check_v2['check_token']
        )
        self.assertTrue(updated['updated'])
        self.assertEqual(updated['commit'], commit_v2)
        self.assertEqual(updated['source']['active'], 'marketplace')
        self.assertEqual(updated['source']['marketplace']['source_id'], 'official')
        installed_manifest = json.loads((self.config.root / 'plugins' / 'local_mkt' / 'plugin.json').read_text())
        self.assertEqual(installed_manifest['version'], '1.1.0')

        # Immediately checking again sees 'same' (commit_v2), still ignoring unreviewed commit_v3
        check_after_v2 = await self.runtime.control.plugins.check_git('local_mkt')
        self.assertEqual(check_after_v2['relation'], 'same')
        self.assertEqual(check_after_v2['remote_commit'], commit_v2)

        # If marketplace is unreachable or plugin is delisted, check_git fails loudly instead of falling back to repo
        market_state['error'] = True
        with self.assertRaisesRegex(ValueError, '无法从市场源'):
            await self.runtime.control.plugins.check_git('local_mkt')
        market_state['error'] = False
        market_state['listed'] = False
        with self.assertRaisesRegex(ValueError, '已不在市场源'):
            await self.runtime.control.plugins.check_git('local_mkt')
        market_state['listed'] = True

        # Unbind marketplace requires explicit confirm=True
        with self.assertRaises(ValueError):
            self.runtime.control.submit('plugin.git_unbind_marketplace', {'id': 'local_mkt', 'confirm': False})
        with self.assertRaisesRegex(ValueError, '请确认解除市场绑定'):
            await self.runtime.control.plugins.unbind_marketplace('local_mkt', confirm=False)

        unbind_receipt = self.runtime.control.submit(
            'plugin.git_unbind_marketplace', {'id': 'local_mkt', 'confirm': True}
        )
        unbind_op = self.runtime.control.operations.get(unbind_receipt['operation_id'], private=True)
        unbind_result = await self.runtime.control.execute(unbind_op)
        self.assertTrue(unbind_result['unbound'])
        self.assertTrue(unbind_result['branch_resolved'])
        self.assertEqual(unbind_result['source']['active'], 'custom')
        self.assertIsNone(unbind_result['source']['marketplace'])
        self.assertEqual(unbind_result['source']['ref'], 'main')
        self.assertEqual(unbind_result['source']['ref_kind'], 'branch')
        self.assertEqual(unbind_result['source']['commit'], commit_v2)

        # After unbinding, git_check inspects the Git repository directly and discovers commit_v3!
        check_repo = await self.runtime.control.plugins.check_git('local_mkt')
        self.assertEqual(check_repo['relation'], 'ahead')
        self.assertEqual(check_repo['ahead'], 1)
        self.assertEqual(check_repo['remote_commit'], commit_v3)
        self.assertIsNone(check_repo['marketplace'])

        updated_repo = await self.runtime.control.plugins.update_git(
            'local_mkt', check_token=check_repo['check_token']
        )
        self.assertTrue(updated_repo['updated'])
        self.assertEqual(updated_repo['commit'], commit_v3)
        self.assertEqual(updated_repo['source']['active'], 'custom')
        installed_manifest = json.loads((self.config.root / 'plugins' / 'local_mkt' / 'plugin.json').read_text())
        self.assertEqual(installed_manifest['version'], '2.0.0')

    async def test_marketplace_rejects_install_without_commit(self):
        async def fake_fetch(url, *, etag='', token=''):
            return {
                'status': 200,
                'etag': '',
                'data': make_index([sample_entry('no_sha_plugin', commit='')]),
            }

        mkt = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        with self.assertRaisesRegex(ValueError, 'commit'):
            await mkt.install('official', 'no_sha_plugin')

    async def test_marketplace_http_api_routes_and_auth(self):
        sha = 'b' * 40

        async def fake_fetch(url, *, etag='', token=''):
            return {'status': 200, 'etag': '', 'data': make_index([sample_entry('api_demo', commit=sha)])}

        self.runtime.marketplace = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        app = FastAPI()

        async def authorize(authorization: str = Header(default='')):
            require_admin(authorization, self.config.token)

        register_marketplace_api(app, authorize, self.runtime)
        register_console_api(app, authorize, self.config, self.store, self.runtime, None)
        headers = {'Authorization': f'Bearer {self.config.token}'}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            unauth = await client.get('/api/plugin-marketplace')
            self.assertEqual(unauth.status_code, 401)

            resp = await client.get('/api/plugin-marketplace', headers=headers)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body['items'][0]['id'], 'api_demo')
            self.assertEqual(body['items'][0]['commit'], sha)

            refreshed = await client.post('/api/plugin-marketplace/refresh', headers=headers, json={})
            self.assertEqual(refreshed.status_code, 200)

            updated = await client.put(
                '/api/plugin-marketplace/settings',
                headers=headers,
                json={'git_mirror': 'https://gh-proxy.com/'},
            )
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()['settings']['git_mirror'], 'https://gh-proxy.com/')

            install_resp = await client.post(
                '/api/plugin-marketplace/install',
                headers=headers,
                json={'source_id': 'official', 'plugin_id': 'api_demo', 'enable': False, 'use_mirror': True},
            )
            self.assertEqual(install_resp.status_code, 200)
            op = self.runtime.control.operations.get(install_resp.json()['operation_id'], private=True)
            self.assertEqual(
                op['payload']['url'],
                'https://gh-proxy.com/https://github.com/example/sbp-demo_plugin.git',
            )
            self.assertEqual(op['payload']['ref'], sha)
            self.assertEqual(op['payload']['marketplace'], {
                'source_id': 'official',
                'source_name': '官方插件市场',
                'plugin_id': 'api_demo',
                'use_mirror': True,
            })

            # Unbind marketplace endpoint requires confirm=True
            unbind_ok = await client.post(
                '/api/plugins/api_demo/git-unbind-marketplace',
                headers=headers,
                json={'confirm': True},
            )
            self.assertEqual(unbind_ok.status_code, 200)
            unbind_op = self.runtime.control.operations.get(unbind_ok.json()['operation_id'], private=True)
            self.assertEqual(unbind_op['action'], 'plugin.git_unbind_marketplace')
            self.assertEqual(unbind_op['payload'], {'id': 'api_demo', 'confirm': True})


if __name__ == '__main__':
    unittest.main()
