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
from sakubot.control.service import Control
from sakubot.marketplace_api import register_marketplace_api
from sakubot.plugin_git import load_sources, public_source, save_sources
from sakubot.plugin_marketplace import (
    CONFIG_KEY,
    FAILURE_TTL,
    SUCCESS_TTL,
    PluginMarketplace,
    check_compatibility,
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
    git(path, 'config', 'user.name', 'Test')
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
    requires_sakubot: str = '>=1.0.0',
    requirements: str | None = None,
    prebuilt: bool = False,
    source_web: bool = False,
    export_extension: bool = True,
    syntax_error: bool = False,
):
    folder.mkdir(parents=True, exist_ok=True)
    if syntax_error:
        init_body = 'def broken(:\n    pass\n'
    elif export_extension:
        init_body = (
            'from sakubot.plugin import Plugin\n'
            'class Extension(Plugin):\n'
            f'    name = {name!r}\n'
        )
    else:
        init_body = 'VALUE = 1\n'
    (folder / '__init__.py').write_text(init_body, encoding='utf-8')
    manifest = {'name': name, 'label': 'Demo Plugin', 'version': version}
    if requires_sakubot:
        manifest['requires'] = {'sakubot': requires_sakubot}
    (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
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
                row['source'] = public_source(sources[name])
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
    latest_commit: str = 'a' * 40,
    verified: bool = True,
    **overrides,
) -> dict:
    entry = {
        'id': plugin_id,
        'name': '演示插件',
        'summary': '用于测试的市场插件',
        'author': {'name': 'tester', 'github': 'tester', 'url': 'https://github.com/tester'},
        'repo': repo,
        'ref': 'main',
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
        'latest_commit': latest_commit,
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
        index_data = json.loads((TEMPLATE_ROOT / 'index.json').read_text(encoding='utf-8'))
        ids = {item['id'] for item in index_data['plugins']}
        self.assertEqual(len(ids), 9)
        self.assertIn('minecraft_status', ids)
        self.assertIn('qq', ids)
        self.assertTrue(all(item['verified'] for item in index_data['plugins']))

    def test_submission_schema_rejects_reserved_ids_and_self_verified(self):
        base = {
            'id': 'demo_ok',
            'name': 'Demo',
            'summary': 'A valid plugin',
            'author': {'name': 'alice', 'github': 'alice'},
            'repo': 'https://github.com/alice/sbp-demo_ok.git',
            'category': 'utility',
        }
        valid = self.validator.validate_submission_data(base, expected_id='demo_ok')
        self.assertEqual(valid['homepage'], 'https://github.com/alice/sbp-demo_ok')

        with self.assertRaises(self.validator.ValidationError):
            self.validator.validate_submission_data({**base, 'verified': True}, expected_id='demo_ok')
        for reserved in ('memory', 'office', 'pdf', 'affect'):
            with self.assertRaises(self.validator.ValidationError):
                self.validator.validate_submission_data({**base, 'id': reserved}, expected_id=reserved)
        with self.assertRaises(self.validator.ValidationError):
            self.validator.validate_submission_data({**base, 'repo': 'file:///tmp/repo'}, expected_id='demo_ok')
        with self.assertRaises(self.validator.ValidationError):
            self.validator.validate_submission_data(
                {**base, 'repo': 'https://user:pass@github.com/alice/sbp-demo_ok.git'}, expected_id='demo_ok'
            )

    def test_remote_inspection_and_index_build_against_local_git_repos(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plugin_repo = init_repo(base / 'sbp-hello_mkt')
            write_plugin(
                plugin_repo,
                name='hello_mkt',
                version='1.3.0',
                requires_sakubot='>=1.0.0',
                requirements='httpx>=0.27\n',
                prebuilt=True,
            )
            commit_sha = commit_all(plugin_repo, 'initial plugin')

            registry_dir = base / 'registry'
            (registry_dir / 'plugins').mkdir(parents=True)
            (registry_dir / 'registry.json').write_text(
                json.dumps({'name': 'Local Market', 'repository': 'owner/mkt', 'branch': 'main'}),
                encoding='utf-8',
            )
            (registry_dir / 'verified.json').write_text(json.dumps(['hello_mkt']), encoding='utf-8')
            (registry_dir / 'plugins' / 'hello_mkt.json').write_text(
                json.dumps({
                    'id': 'hello_mkt',
                    'name': 'Hello Market',
                    'summary': 'Local git test plugin',
                    'author': {'name': 'tester', 'github': 'tester'},
                    'repo': plugin_repo.as_uri(),
                    'ref': 'main',
                    'category': 'utility',
                    'tags': ['demo'],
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
            self.assertTrue(item['verified'])
            self.assertEqual(item['version'], '1.3.0')
            self.assertEqual(item['requires_sakubot'], '>=1.0.0')
            self.assertEqual(item['page_mode'], 'prebuilt')
            self.assertEqual(item['dependencies'], ['httpx>=0.27'])
            self.assertEqual(item['latest_commit'], commit_sha)

            # Reject broken packages: syntax error, missing Extension, symlink, bad requirement URL
            bad_cases = [
                ('bad_syntax', dict(syntax_error=True)),
                ('no_ext', dict(export_extension=False)),
                ('bad_req', dict(requirements='pkg @ https://example.com/pkg.whl\n')),
            ]
            for cid, kwargs in bad_cases:
                bad_repo = init_repo(base / cid)
                write_plugin(bad_repo, name=cid, **kwargs)
                commit_all(bad_repo)
                with self.assertRaises(self.validator.ValidationError):
                    self.validator.inspect_remote_plugin(
                        {'id': cid, 'repo': bad_repo.as_uri(), 'ref': 'main', 'subdir': ''},
                        allow_file_repo=True,
                    )

            symlink_repo = init_repo(base / 'sym_plugin')
            write_plugin(symlink_repo, name='sym_plugin')
            (symlink_repo / 'escape.txt').symlink_to('/etc/hosts')
            commit_all(symlink_repo)
            with self.assertRaises(self.validator.ValidationError):
                self.validator.inspect_remote_plugin(
                    {'id': 'sym_plugin', 'repo': symlink_repo.as_uri(), 'ref': 'main', 'subdir': ''},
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
        # Official raw.githubusercontent.com receives token; third-party URL does NOT
        by_url = dict(received_tokens)
        self.assertEqual(
            by_url['https://raw.githubusercontent.com/sakulin2025/sakubot-marketplace/main/index.json'],
            'ghp_secret_token_value',
        )
        self.assertEqual(by_url['https://custom.example.com/index.json'], '')

        # Earlier source wins duplicate ID
        by_id = {item['id']: item for item in snap['items']}
        self.assertEqual(by_id['shared_plugin']['name'], '来自官方源')
        self.assertIn('custom_only', by_id)

        # Blank github_token preserves saved token; raw_mirror strips token from GitHub source
        received_tokens.clear()
        snap2 = await mkt.update_settings({'raw_mirror': 'https://gh-proxy.com/', 'github_token': ''})
        self.assertTrue(snap2['settings']['github_token_configured'])
        self.assertEqual(self.store.kv_get(CONFIG_KEY)['github_token'], 'ghp_secret_token_value')
        self.assertTrue(all(token == '' for _, token in received_tokens))

        # Explicit clear_github_token removes token
        snap3 = await mkt.update_settings({'clear_github_token': True})
        self.assertFalse(snap3['settings']['github_token_configured'])
        self.assertEqual(self.store.kv_get(CONFIG_KEY)['github_token'], '')

        # Cannot remove builtin official source
        with self.assertRaises(ValueError):
            await mkt.update_settings({
                'sources': [{'id': 'only_custom', 'name': 'X', 'kind': 'url', 'url': 'https://a.example/i.json'}]
            })

    async def test_compatibility_reconciliation_and_git_install_handoff(self):
        plugin_repo = init_repo(Path(self.tmp.name) / 'sbp-local_mkt')
        write_plugin(plugin_repo, name='local_mkt', version='1.0.0', requires_sakubot='>=1.0.0')
        commit_v1 = commit_all(plugin_repo, 'v1')

        async def fake_fetch(url, *, etag='', token=''):
            return {
                'status': 200,
                'etag': '',
                'data': make_index([
                    sample_entry(
                        'local_mkt',
                        repo=plugin_repo.as_uri(),
                        version='1.0.0',
                        requires_sakubot='>=1.0.0',
                        latest_commit=commit_v1,
                    ),
                    sample_entry(
                        'future_only',
                        version='2.0.0',
                        requires_sakubot='>=99.0.0',
                    ),
                ]),
            }

        mkt = PluginMarketplace(
            self.runtime, fetcher=fake_fetch, clock=self.clock, allow_file_repo=True
        )
        snap = await mkt.snapshot()
        items = {item['id']: item for item in snap['items']}
        self.assertTrue(items['local_mkt']['compatible'])
        self.assertFalse(items['local_mkt']['installed'])
        self.assertFalse(items['future_only']['compatible'])
        self.assertIn(__version__, items['future_only']['compatibility_reason'])

        with self.assertRaises(ValueError):
            await mkt.install('official', 'future_only')

        # Submit install via marketplace -> queues plugin.git_install -> execute transaction
        receipt = await mkt.install('official', 'local_mkt', enable=True)
        op = self.runtime.control.operations.get(receipt['operation_id'], private=True)
        self.assertEqual(op['action'], 'plugin.git_install')
        result = await self.runtime.control.execute(op)
        self.assertEqual(result['name'], 'local_mkt')
        self.assertTrue(result['enabled'])

        # Snapshot now reflects installed state and matches repo
        after = await mkt.snapshot()
        installed_item = next(item for item in after['items'] if item['id'] == 'local_mkt')
        self.assertTrue(installed_item['installed'])
        self.assertTrue(installed_item['installed_loaded'])
        self.assertTrue(installed_item['installed_has_git'])
        self.assertTrue(installed_item['installed_repo_matches'])
        self.assertFalse(installed_item['update_available'])

        # Duplicate install is rejected
        with self.assertRaises(ValueError):
            await mkt.install('official', 'local_mkt')

        # Simulate newer remote commit in index -> update_available flips True
        stored_sources = load_sources(self.store)
        stored_sources['local_mkt']['commit'] = '0' * 40
        save_sources(self.store, stored_sources)
        after_outdated = await mkt.snapshot()
        outdated_item = next(item for item in after_outdated['items'] if item['id'] == 'local_mkt')
        self.assertTrue(outdated_item['update_available'])

    async def test_marketplace_http_api_routes_and_auth(self):
        async def fake_fetch(url, *, etag='', token=''):
            return {'status': 200, 'etag': '', 'data': make_index([sample_entry('api_demo')])}

        self.runtime.marketplace = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        app = FastAPI()

        async def authorize(authorization: str = Header(default='')):
            require_admin(authorization, self.config.token)

        register_marketplace_api(app, authorize, self.runtime)
        headers = {'Authorization': f'Bearer {self.config.token}'}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            unauth = await client.get('/api/plugin-marketplace')
            self.assertEqual(unauth.status_code, 401)

            resp = await client.get('/api/plugin-marketplace', headers=headers)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body['items'][0]['id'], 'api_demo')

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


if __name__ == '__main__':
    unittest.main()
