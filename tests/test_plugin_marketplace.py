import importlib.util
import zipfile
import shutil
import hashlib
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
from sakubot.plugin_build import describe
from sakubot.control.service import Control
from sakubot.marketplace_api import register_marketplace_api
from sakubot.plugin_build import load_sources, save_sources
from sakubot.plugin_marketplace import (
    CONFIG_KEY,
    FAILURE_TTL,
    SUCCESS_TTL,
    PluginMarketplace,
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
                row['source'] = describe(sources[name])
            rows.append(row)
        return rows


def make_index(plugins: list[dict], *, repo: str = 'sakulin2025/sakubot-marketplace', branch: str = 'main') -> dict:
    return {
        'schema_version': 2,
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


def sample_entry(plugin_id='demo_plugin', *, publisher='tester', repo='https://github.com/example/demo.zip',
                 version='1.2.0', **overrides):
    return {'id': plugin_id, 'name': 'Demo', 'version': version, 'publisher': publisher,
            'revision': 1, 'web': {'build': 'none'},
            'package_id': plugin_id + '@' + publisher, 'artifact': {'url': repo, 'sha256': 'a' * 64},
            **overrides}


validator = _load_template_module('validate_submission', TEMPLATE_ROOT / 'scripts/validate_submission.py')
builder = _load_template_module('market_builder', TEMPLATE_ROOT / 'scripts/build_index.py')


class MarketplaceTemplateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = init_repo(Path(tmp.name) / 'market')
        shutil.copy(TEMPLATE_ROOT / 'registry.json', self.root)
        self.package = self.root / 'plugins/alice/weather'
        write_plugin(self.package, 'weather', summary='test', requirements='requests>=2')
        self.base = commit_all(self.root)

    def test_market_publisher_requires_admin(self):
        package = self.root / 'plugins/root/demo_devtool'
        write_plugin(package, 'demo_devtool')
        commit_all(self.root)
        for actor in ('alice', 'Root'):
            with self.assertRaises(ValueError):
                builder.check_pr(self.root, self.base, actor)
        builder.check_pr(self.root, self.base, 'alice', admin=True)
        self.assertFalse(validator.inspect_package(package, 'root', package.name)['author']['github'])
        base = git(self.root, 'rev-parse', 'HEAD')
        write_plugin(self.package, 'weather', '1.0.1')
        commit_all(self.root)
        with self.assertRaises(ValueError):
            builder.check_pr(self.root, base, 'bob', admin=True)

    def test_incremental_release_owner_version_and_rebuild(self):
        root = self.root
        index = builder.build(root, root / 'first')
        item = index['plugins'][0]
        self.assertEqual(item['package_id'], 'weather@alice')
        self.assertEqual(item['summary'], 'test')
        self.assertEqual(item['dependencies'], ['requests>=2'])
        self.assertEqual(index, builder.build(root, root / 'second'))
        shutil.copy(root / 'first/index.json', root)
        self.assertEqual(builder.build(root, root / 'next'), index)
        self.assertFalse(list((root / 'next').glob('*.zip')))
        self.assertEqual(builder.build(root, root / 'rebuilt', True), index)
        (self.package / 'new.py').write_text('a=2')
        commit_all(root)
        with self.assertRaises(ValueError):
            builder.build(root, root / 'invalid')
        with self.assertRaises(ValueError):
            builder.check_pr(root, self.base, 'alice')
        base = git(root, 'rev-parse', 'HEAD')
        write_plugin(self.package, 'weather', '1.0.1')
        commit_all(root)
        builder.check_pr(root, base, 'Alice')
        with self.assertRaises(ValueError):
            builder.check_pr(root, base, 'bob')
        self.assertEqual(builder.build(root, root / 'new')['plugins'][0]['version'], '1.0.1')

    def test_empty_web_scaffolding_is_not_a_page(self):
        from sakubot.plugin_build import validate_package
        (self.package / 'web/src').mkdir(parents=True)
        self.assertEqual(validate_package(self.package)['page_mode'], 'none')
        self.assertEqual(builder.build(self.root, self.root / 'out')['plugins'][0]['web'], {'build': 'none'})

    def test_prebuilt_wasm_and_excluded_sources(self):
        write_plugin(self.package, 'weather', prebuilt=True, source_web=True)
        binary = self.package / 'web/dist/engine.wasm'
        binary.write_bytes(b'\x00asm\x01\x00\x00\x00')
        manifest = self.package / 'plugin.json'
        data = json.loads(manifest.read_text())
        data['web'] = {'build': 'prebuilt'}
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'WASM'):
            builder.build(self.root, self.root / 'invalid')
        data['web']['assets'] = [{'path': 'web/dist/engine.wasm', 'origin': 'example', 'purpose': 'test'}]
        manifest.write_text(json.dumps(data))
        out = self.root / 'out'
        with patch.object(builder, 'compile_page', side_effect=AssertionError):
            entry = builder.build(self.root, out)['plugins'][0]
        self.assertEqual(entry['web'], {'build': 'prebuilt'})
        with zipfile.ZipFile(next(out.glob('*.zip'))) as archive:
            self.assertNotIn('web/index.html', archive.namelist())
            self.assertEqual(archive.read('web/dist/engine.wasm'), binary.read_bytes())
        (self.package / 'native.so').write_bytes(b'test')
        with self.assertRaisesRegex(ValueError, '原生库'):
            builder.build(self.root, out)

    def test_sdk_revision_and_deterministic_rebuild(self):
        write_plugin(self.package, 'weather', source_web=True)
        out = self.root / 'dist'

        def compile_fixture(source, dest):
            dest.mkdir(parents=True)
            (dest / 'index.html').write_text('compiled')

        with patch.object(builder, 'compile_page', side_effect=compile_fixture) as compiler:
            first = builder.build(self.root, out)
            self.assertEqual(first['plugins'][0]['revision'], 1)
            shutil.copy(out / 'index.json', self.root)
            self.assertEqual(first, builder.build(self.root, out))
            self.assertEqual(compiler.call_count, 1)
            with patch.dict(builder.SDK, generation=2):
                second = builder.build(self.root, out)
                self.assertEqual(second['plugins'][0]['revision'], 2)
                shutil.copy(out / 'index.json', self.root)
                self.assertEqual(second, builder.build(self.root, out, True))
            self.assertEqual(len(list(out.glob('*.zip'))), 2)
            write_plugin(self.package, 'weather', '1.0.1', source_web=True)
            latest = builder.build(self.root, out)['plugins'][0]
            self.assertEqual(latest['revision'], 1)

    def test_bad_source_and_paths(self):
        for kwargs in [{'syntax_error': True}, {'export_extension': False}, {'version': 'vbad'}]:
            write_plugin(self.package, 'weather', **kwargs)
            with self.assertRaises(ValueError):
                builder.build(self.root, self.root / 'invalid')
        write_plugin(self.package, 'weather')
        (self.package / 'link').symlink_to('plugin.json')
        with self.assertRaises(ValueError):
            builder.build(self.root, self.root / 'invalid')

    def test_custom_icons_auto_discovery_explicit_file_and_svg_security(self):
        import base64

        png_bytes = base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
        )
        svg_bytes = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<circle cx="12" cy="12" r="10" fill="#2563eb"/>'
            b'</svg>'
        )

        # Without custom icon: icon_data is omitted from index.json
        base_out = self.root / 'dist-base'
        base_entry = builder.build(self.root, base_out)['plugins'][0]
        self.assertNotIn('icon_data', base_entry)

        # Auto-discovered icon.png is embedded in index.json and included in ZIP
        write_plugin(self.package, 'weather', '1.0.1', icon='chat')
        (self.package / 'icon.png').write_bytes(png_bytes)
        png_out = self.root / 'dist-png'
        png_entry = builder.build(self.root, png_out)['plugins'][0]
        self.assertEqual(png_entry['icon'], 'chat')
        self.assertEqual(png_entry['icon_data'], 'data:image/png;base64,' + base64.b64encode(png_bytes).decode())
        with zipfile.ZipFile(next(png_out.glob('*.zip'))) as archive:
            self.assertEqual(archive.read('icon.png'), png_bytes)

        # Explicit icon_file pointing to clean SVG overrides root icon.png
        (self.package / 'assets').mkdir()
        (self.package / 'assets' / 'logo.svg').write_bytes(svg_bytes)
        manifest = self.package / 'plugin.json'
        data = json.loads(manifest.read_text(encoding='utf-8'))
        data['version'] = '1.0.2'
        data['icon_file'] = 'assets/logo.svg'
        manifest.write_text(json.dumps(data), encoding='utf-8')
        data['icon_monochrome'] = True
        manifest.write_text(json.dumps(data))
        svg_out = self.root / 'dist-svg'
        svg_entry = builder.build(self.root, svg_out)['plugins'][0]
        self.assertEqual(svg_entry['icon_data'], 'data:image/svg+xml;base64,' + base64.b64encode(svg_bytes).decode())
        with zipfile.ZipFile(next(svg_out.glob('*.zip'))) as archive:
            self.assertEqual(archive.read('assets/logo.svg'), svg_bytes)

        self.assertTrue(svg_entry['icon_monochrome'])
        data['icon_background'] = '#fff'
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'icon_background'):
            builder.build(self.root, self.root / 'conflict')
        del data['icon_monochrome']
        # Explicit icon_file="" disables auto-discovery
        data['icon_file'] = ''
        manifest.write_text(json.dumps(data), encoding='utf-8')
        disabled_entry = builder.build(self.root, self.root / 'dist-disabled')['plugins'][0]
        self.assertNotIn('icon_data', disabled_entry)
        self.assertEqual(disabled_entry['icon_background'], '#fff')

        # Unsafe SVG, xml-stylesheet PI, web/ path, and bad PNG magic bytes are rejected
        data['icon_file'] = 'assets/logo.svg'
        manifest.write_text(json.dumps(data), encoding='utf-8')
        for bad_svg in (
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<?xml-stylesheet type="text/css" href="https://evil.test/a.css"?><svg xmlns="http://www.w3.org/2000/svg"/>',
        ):
            (self.package / 'assets' / 'logo.svg').write_bytes(bad_svg)
            with self.assertRaises(ValueError):
                builder.build(self.root, self.root / 'dist-bad-svg')

        data['icon_file'] = 'web/icon.png'
        manifest.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(ValueError):
            builder.build(self.root, self.root / 'dist-web-icon')

        data.pop('icon_file')
        manifest.write_text(json.dumps(data), encoding='utf-8')
        (self.package / 'icon.png').write_bytes(b'fake-png')
        with self.assertRaises(ValueError):
            builder.build(self.root, self.root / 'dist-bad-png')

    def test_zip_rejects_unsafe_entries_and_identity_mismatch(self):
        from sakubot.marketplace_package import unpack
        path = self.root / 'test.zip'
        for key in ('../escape', '/absolute', 'a/../../z', 'a\\b', 'normal'):
            with zipfile.ZipFile(path, 'w') as archive:
                archive.write(self.package / 'plugin.json', 'plugin.json')
                archive.writestr(key, 'test')
            with self.assertRaises(ValueError):
                unpack(path, self.root / 'extracted', 'other', '1.0.0')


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

    async def operation(self, action, name='weather', **kwargs):
        from sakubot.control.development import is_immediate
        control = self.runtime.control
        payload = {'id':name, **kwargs}
        if is_immediate(self.runtime, action, payload):
            return await control.development_change(action, payload)
        receipt = control.submit('plugin.' + action, payload)
        return await control.execute(control.operations.get(receipt['operation_id'], private=True))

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
        self.assertEqual(xss_item['homepage'], '')

    def test_parse_index_sanitizes_custom_icon_data(self):
        import base64

        source = {'id': 'official', 'name': '官方', 'repository': 'sakulin2025/sakubot-marketplace', 'branch': 'main'}
        png_data = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
        svg_data = 'data:image/svg+xml;base64,' + base64.b64encode(
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/></svg>'
        ).decode()
        bad_svg_data = 'data:image/svg+xml;base64,' + base64.b64encode(
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle cx="8" cy="8" r="6"/></svg>'
        ).decode()
        payload = make_index([
            sample_entry('with_png', icon='chat', icon_data=png_data, icon_background='#112233'),
            sample_entry('with_svg', icon='code', icon_data=svg_data, icon_monochrome=True),
            sample_entry('bad_svg', icon='bell', icon_data=bad_svg_data),
            sample_entry('external_url', icon='star', icon_data='https://evil.test/icon.png'),
        ])
        parsed = parse_index_payload(payload, source)
        by_id = {item['id']: item for item in parsed['plugins']}
        self.assertEqual(by_id['with_png']['icon_data'], png_data)
        self.assertEqual(by_id['with_png']['icon_background'], '#112233')
        self.assertTrue(by_id['with_svg']['icon_monochrome'])
        self.assertEqual(by_id['with_svg']['icon_data'], svg_data)
        self.assertEqual(by_id['bad_svg']['icon_data'], '')
        self.assertEqual(by_id['bad_svg']['icon'], 'bell')
        self.assertEqual(by_id['external_url']['icon_data'], '')
        self.assertEqual(by_id['external_url']['icon'], 'star')

    async def test_local_market_install_preserves_custom_icon_end_to_end(self):
        from sakubot.plugin import Registry
        from sakubot.plugin_icons import icon_version

        svg_bytes = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<rect width="24" height="24" rx="6" fill="#0ea5e9"/>'
            b'</svg>'
        )
        root = Path(self.tmp.name) / 'market-icon'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        package = root / 'plugins/alice/weather'
        write_plugin(package, 'weather', icon='globe')
        (package / 'icon.svg').write_bytes(svg_bytes)
        dist = root / 'dist'
        builder.build(root, dist)

        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', dist))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', dist))
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        snap = await market.snapshot()
        self.assertEqual(len(snap['items']), 1)
        self.assertTrue(snap['items'][0]['icon_data'].startswith('data:image/svg+xml;base64,'))

        receipt = await market.install('official', 'weather@alice')
        op = self.runtime.control.operations.get(receipt['operation_id'])
        await self.runtime.control.execute(op)

        real_registry = Registry()
        real_registry.runtime = SimpleNamespace(config=self.config, store=self.store, registry=real_registry)
        catalog = {row['name']: row for row in real_registry.installed_catalog()}
        self.assertEqual(
            catalog['weather']['icon_url'],
            f'/api/plugins/weather/icon/{icon_version(svg_bytes)}',
        )
        self.assertEqual(real_registry.plugin_icon_resource('weather', icon_version(svg_bytes)), ('image/svg+xml', svg_bytes))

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

    async def test_settings_token_security_and_multi_source_identity(self):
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
        self.assertEqual([i['source_id'] for i in snap['items'] if i['id'] == 'shared_plugin'], ['official', 'custom'])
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

    async def test_market_sdk_installs_without_node_and_updates_by_revision(self):
        root = Path(self.tmp.name) / 'market'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        write_plugin(root / 'plugins/alice/weather', 'weather', source_web=True)
        out = root / 'dist'

        def build_page(source, dest):
            dest.mkdir(parents=True)
            (dest / 'index.html').write_text('compiled-' + str(builder.SDK['generation']))

        self.enterContext(patch.object(builder, 'compile_page', side_effect=build_page))
        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', out))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', out))
        self.enterContext(patch('sakubot.plugin_build.build_page', side_effect=AssertionError('unexpected local build')))
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        control = self.runtime.control
        builder.build(root, out)
        shutil.copy(out / 'index.json', root)
        op = await market.install('official', 'weather@alice')
        await control.execute(control.operations.get(op['operation_id']))
        web = self.data_root / 'plugins/weather/web'
        self.assertFalse((web / 'index.html').exists())
        self.assertEqual((web / 'dist/index.html').read_text(), 'compiled-1')
        with patch.dict(builder.SDK, generation=2):
            builder.build(root, out)
        self.assertTrue((await market.snapshot())['items'][0]['update_available'])
        result = await self.operation('marketplace_update')
        self.assertEqual(result['source']['marketplace']['revision'], 2)
        self.assertEqual((web / 'dist/index.html').read_text(), 'compiled-2')
        self.assertFalse((await market.snapshot())['items'][0]['update_available'])
        shutil.copy(root / 'index.json', out)
        with self.assertRaises(ValueError):
            await self.operation('marketplace_update')

    async def test_legacy_runtime_keeps_namespace_and_rejects_duplicate(self):
        from sakubot.runtime import Runtime
        from sakubot.plugin_packages import export_package
        runtime = Runtime(self.config, self.store)
        registry = runtime.registry
        registry.runtime = runtime
        for owner in ('dev1', 'dev-2'):
            name = 'weather@' + owner
            folder = self.data_root / 'plugins' / name
            write_plugin(folder, 'weather')
            (folder / '__init__.py').write_text("""
from sakubot.plugin import Plugin
class Extension(Plugin):
    name = 'weather'
    def __init__(self, runtime):
        super().__init__(runtime)
        self.configure({'label': self.id})
    def setup(self):
        self.state.set('owner', self.id)
        self.page('panel', 'Weather', self.data_dir)
        self.trigger_source('updated', 'Updated')
""")
            if owner == 'dev-2':
                with self.assertRaisesRegex(ValueError, '同名'):
                    await registry.enable(name)
                continue
            await registry.enable(name)
            self.assertEqual(self.store.kv_get(name + ':owner'), name)
            self.assertTrue((self.data_root / 'plugin_data' / name).is_dir())
            self.assertIn(name + '.updated', runtime.scripts.sources.sources)
            self.assertEqual(registry.pages[name, 'panel']['route'], '/extensions/' + name + '/panel')
        self.assertFalse((self.data_root / 'plugin_data/weather').exists())
        self.assertFalse(registry.loaded('weather@dev-2'))
        self.assertIn('weather@dev1.updated', runtime.scripts.sources.sources)
        package = export_package(self.config, self.store, 'weather@dev1', True)
        with zipfile.ZipFile(package) as z:
            self.assertEqual(json.loads(z.read('sakubot-plugin.json'))['id'], 'weather@dev1')

    async def test_bootstrap_normalizes_package_only(self):
        from sakubot import preinstalled
        old = self.data_root / 'plugins/weather'
        write_plugin(old, 'weather')
        data = self.data_root / 'plugin_data/weather'
        data.mkdir()
        (data / 'config.json').write_text('{"kept":true}')
        self.store.kv_set('weather:settings', {'old': True})
        self.store.kv_set('conversation.current', 'weather.home')
        self.store.kv_set('personas', {'one': {'visible_plugins': ['weather']}})
        self.config.settings.plugins = ['weather']
        save_sources(self.store, {'weather': {'marketplace': {'source_id': 'official',
            'package_id': 'alice/weather', 'plugin_id': 'weather'}}})
        for _ in range(2):
            preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(load_sources(self.store)['weather']['marketplace']['package_id'], 'weather@alice')
        self.assertEqual(self.config.settings.plugins, ['weather'])
        self.assertEqual(self.store.kv_get('personas')['one']['visible_plugins'], ['weather'])
        self.assertEqual(self.store.kv_get('weather:settings'), {'old': True})
        self.assertEqual(self.store.kv_get('conversation.current'), 'weather.home')
        self.assertTrue((old / '__init__.py').is_file())
        self.assertEqual((data / 'config.json').read_text(), '{"kept":true}')

    async def test_package_lifecycle_and_conflict(self):
        root = Path(self.tmp.name) / 'market'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        package = root / 'plugins/alice/weather'
        write_plugin(package, 'weather')
        write_plugin(root / 'plugins/bob/weather', 'weather')
        dist = root / 'dist'
        builder.build(root, dist)
        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', dist))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', dist))
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        control = self.runtime.control
        self.assertEqual(len((await market.snapshot())['items']), 2)
        receipt = await market.install('official', 'weather@alice')
        op = control.operations.get(receipt['operation_id'])
        result = await control.execute(op)
        self.assertEqual(result['source']['marketplace']['version'], '1.0.0')
        one, two = (await market.snapshot())['items']
        self.assertTrue(one['installed'])
        self.assertTrue(two['conflict'])
        self.assertEqual(one['runtime_id'], 'weather')
        self.assertFalse(two['installed'])
        self.assertNotIn('installed_state', one)
        with self.assertRaises(ValueError):
            await market.install('official', 'weather@bob')
        self.assertFalse((self.data_root / 'plugins/weather@bob').exists())
        write_plugin(package, 'weather', '1.1.0')
        index = builder.build(root, dist)
        self.assertTrue((await market.snapshot())['items'][0]['update_available'])
        archive = next(dist.glob('alice.*1.1.0-r1.zip'))
        good = archive.read_bytes()
        archive.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            await self.operation('marketplace_update')
        self.assertEqual(load_sources(self.store)['weather']['marketplace']['version'], '1.0.0')
        archive.write_bytes(good)
        await self.operation('marketplace_update')
        self.assertFalse((await market.snapshot())['items'][0]['update_available'])
        index['plugins'][0]['artifact']['sha256'] = 'f' * 64
        (dist / 'index.json').write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, '摘要'):
            await self.operation('marketplace_update')
        index['plugins'].pop(0)
        (dist / 'index.json').write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, '已不在'):
            await self.operation('marketplace_update')

    async def test_global_update_state_projection_and_persistence(self):
        from sakubot.plugin import Registry
        root = Path(self.tmp.name) / 'market'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        package = root / 'plugins/alice/weather'
        write_plugin(package, 'weather', '1.0.0')
        dist = root / 'dist'
        builder.build(root, dist)
        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', dist))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', dist))
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        receipt = await market.install('official', 'weather@alice')
        await self.runtime.control.execute(self.runtime.control.operations.get(receipt['operation_id']))
        await market.snapshot()
        initial = market.update_state()
        self.assertEqual(initial['updates'], {})

        write_plugin(package, 'weather', '1.1.0')
        builder.build(root, dist)
        snap = await market.snapshot()
        self.assertTrue(snap['items'][0]['update_available'])
        state = market.update_state()
        self.assertIn('weather', state['updates'])
        self.assertEqual(state['updates']['weather']['version'], '1.1.0')
        self.assertGreater(state['revision'], initial['revision'])

        binding = load_sources(self.store)['weather']['marketplace']
        self.assertEqual(market.plugin_update('weather', binding)['version'], '1.1.0')

        registry = Registry()
        registry.runtime = SimpleNamespace(
            config=self.config, store=self.store, registry=registry, marketplace=market,
        )
        catalog = {row['name']: row for row in registry.installed_catalog()}
        self.assertTrue(catalog['weather']['update_available'])
        self.assertEqual(catalog['weather']['update']['version'], '1.1.0')

        restored = PluginMarketplace(SimpleNamespace(store=self.store))
        self.assertEqual(restored.update_state()['updates']['weather']['version'], '1.1.0')
        self.assertEqual(restored.update_state()['revision'], state['revision'])

        sources = load_sources(self.store)
        sources['weather']['development'] = True
        save_sources(self.store, sources)
        self.assertEqual(market.update_state()['updates'], {})
        self.assertEqual(market._record_updates([], {'official': {'status': 'error'}})['updates'], {})
        self.assertFalse((await market.snapshot())['items'][0]['update_available'])
        self.assertEqual(market.update_state()['updates'], {})
        sources['weather'].pop('development')
        save_sources(self.store, sources)
        self.assertTrue((await market.snapshot())['items'][0]['update_available'])
        self.assertIn('weather', market.update_state()['updates'])

        await self.operation('marketplace_update')
        updated = load_sources(self.store)['weather']['marketplace']
        self.assertIsNone(market.plugin_update('weather', updated))
        await market.snapshot()
        self.assertNotIn('weather', market.update_state()['updates'])

    def test_update_state_preserves_last_good_for_failed_sources(self):
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        info = {
            'version': '1.1.0', 'revision': 1, 'source_id': 'official',
            'source_name': 'Market', 'package_id': 'weather@alice',
            'installed_version': '1.0.0', 'installed_revision': 1,
        }
        market._update_state = {'revision': 3, 'checked_at': 1.0, 'updates': {'weather': info}}
        failed = market._record_updates([], {'official': {'status': 'error'}})
        self.assertEqual(failed['updates'], {'weather': info})
        self.assertEqual(failed['revision'], 3)
        disabled = market._record_updates([], {'official': {'status': 'disabled'}})
        self.assertEqual(disabled['updates'], {})
        self.assertEqual(disabled['revision'], 4)

    async def test_preinstalled_marketplace_install_and_development_round_trip(self):
        from sakubot import preinstalled
        root = Path(self.tmp.name) / 'market'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        package = root / 'plugins/sakulin2025/qq'
        write_plugin(package, 'qq', '1.2.0')
        dist = root / 'dist'
        builder.build(root, dist)
        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', dist))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', dist))
        self.enterContext(patch.object(preinstalled, 'PACKAGES', root / 'absent'))
        market = self.runtime.marketplace = PluginMarketplace(self.runtime)
        control = self.runtime.control
        self.store.kv_set('qq:settings', 'kept')
        receipt = await market.install('official', 'qq@sakulin2025')
        result = await control.execute(control.operations.get(receipt['operation_id']))
        self.assertFalse(result['enabled'])
        self.assertEqual(result['source']['marketplace']['package_id'], 'qq@sakulin2025')
        dev = self.data_root / 'workspace/dev'
        write_plugin(dev, 'qq', '1.3.0')
        name = 'qq'
        await self.operation('dev_enable', name)
        await self.operation('dev_bind', name, path=str(dev))
        manifest = self.data_root / 'plugins' / name / 'plugin.json'
        self.assertEqual(json.loads(manifest.read_text())['version'], '1.2.0')
        await self.operation('dev_apply', name)
        self.assertEqual(json.loads(manifest.read_text())['version'], '1.3.0')
        for args in ({}, {'confirm':True}, {'confirm':False,'clear_data':False}):
            with self.assertRaises(ValueError):
                await self.operation('dev_exit', name, **args)
        with patch('sakubot.control.development.stage_release', side_effect=ValueError('offline')):
            with self.assertRaisesRegex(ValueError,'offline'):
                await self.operation('dev_exit', name, confirm=True, clear_data=True)
        self.assertEqual(json.loads(manifest.read_text())['version'], '1.3.0')
        await self.operation('dev_exit', name, confirm=True, clear_data=False)
        self.assertEqual(json.loads(manifest.read_text())['version'], '1.2.0')
        self.assertEqual(self.store.kv_get('qq:settings'), 'kept')
        self.assertEqual(load_sources(self.store)['qq']['marketplace']['version'], '1.2.0')

    async def test_legacy_preinstalled_migration_without_bundles(self):
        from sakubot import preinstalled
        self.enterContext(patch.object(preinstalled, 'PACKAGES', self.data_root / 'no-image-bundles'))
        self.store.kv_set(preinstalled.KEY, {'ids': ['qq', 'mattermost']})
        for name in ['qq', 'mattermost']:
            write_plugin(self.data_root / 'plugins' / name, name)
        save_sources(self.store, {
            'qq': {'url': 'https://github.com/sakulin2025/sbp-qq.git', 'ref': 'main', 'program_hash': 'keep'},
            'mattermost': {'active': 'dev', 'url': 'https://example.com/custom.git', 'ref': 'feature'},
        })
        preinstalled.bootstrap(self.config, self.store)
        sources = load_sources(self.store)
        self.assertEqual(sources['qq']['marketplace']['package_id'], 'qq@sakulin2025')
        self.assertEqual(sources['qq']['program_hash'], 'keep')
        self.assertEqual(sources['mattermost']['development'], True)
        self.assertNotIn('ref', sources['mattermost'])
        preinstalled.bootstrap(self.config, self.store)
        self.assertEqual(sources, load_sources(self.store))

    async def test_download_and_hash_verification(self):
        from sakubot.marketplace_package import download
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b'zip')))
        path = self.data_root / 'sample.zip'
        with patch('sakubot.marketplace_package.httpx.AsyncClient', return_value=client):
            await download('https://example.org/test.zip', path, hashlib.sha256(b'zip').hexdigest())
        self.assertEqual(path.read_bytes(), b'zip')

    async def test_marketplace_http_api_routes_and_auth(self):
        sha = 'a' * 64

        async def fake_fetch(url, *, etag='', token=''):
            return {'status': 200, 'etag': '', 'data': make_index([sample_entry('api_demo')])}

        self.runtime.marketplace = PluginMarketplace(self.runtime, fetcher=fake_fetch, clock=self.clock)
        triggered = []
        self.runtime.trigger_update_check = lambda: triggered.append(1)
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
            self.assertEqual(body['items'][0]['artifact']['sha256'], sha)
            self.assertEqual(len(triggered), 1)

            refreshed = await client.post('/api/plugin-marketplace/refresh', headers=headers, json={})
            self.assertEqual(refreshed.status_code, 200)
            self.assertEqual(len(triggered), 2)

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
                json={'source_id': 'official', 'package_id': 'api_demo@tester', 'enable': False, 'use_mirror': True},
            )
            self.assertEqual(install_resp.status_code, 200)
            op = self.runtime.control.operations.get(install_resp.json()['operation_id'], private=True)
            self.assertEqual(op['action'], 'plugin.marketplace_install')
            self.assertEqual(op['payload']['package_id'], 'api_demo@tester')
            self.assertEqual(op['payload']['sha256'], sha)
            self.assertTrue(op['payload']['use_mirror'])

            write_plugin(self.data_root / 'plugins' / 'api_demo', 'api_demo')
            resp = await client.post('/api/plugins/api_demo/development/dev_enable', headers=headers, json={})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()['source']['development'])
            self.assertNotIn('operation_id', resp.json())
            self.assertFalse(self.store.one("SELECT 1 FROM system_operations WHERE action='plugin.dev_enable'"))

    async def test_conversion_and_activation_rollback(self):
        from sakubot.control.development import candidates
        root = Path(self.tmp.name) / 'market'
        root.mkdir()
        shutil.copy(TEMPLATE_ROOT / 'registry.json', root)
        for name in ('weather','cloud','sun'):
            write_plugin(root / 'plugins/alice' / name, name)
            write_plugin(self.data_root / 'plugins' / name, name, '2.0.0')
        dist = root / 'dist'
        builder.build(root, dist)
        self.enterContext(patch('sakubot.plugin_marketplace.LOCAL_MARKET', dist))
        self.enterContext(patch('sakubot.marketplace_package.LOCAL_MARKET', dist))
        self.runtime.marketplace = PluginMarketplace(self.runtime)
        self.assertEqual((await candidates(self.runtime, 'weather'))[0]['package_id'], 'weather@alice')
        for name, opt in [('weather',False), ('cloud',True), ('sun',None)]:
            target = name+'@alice'
            args = dict(source_id='official', package_id=target)
            if opt is None:
                await self.operation('dev_enable',name)
                src = self.data_root / 'workspace/sun'
                write_plugin(src,name)
                await self.operation('dev_bind',name,path=str(src))
            else:
                args['enter_development'] = opt
            self.runtime.registry.loaded_ids.add(name)
            self.config.settings.plugins = [name]
            self.store.kv_set(name+':k', 'saved')
            data = self.data_root / 'plugin_data' / name
            data.mkdir()
            (data/'config.json').write_text('{}')
            self.store.kv_set('personas',{'one':{'visible_plugins':[name]}})
            with patch.object(self.runtime.registry, 'enable', side_effect=[ValueError('bad load'),None]):
                with self.assertRaisesRegex(ValueError, 'bad load'):
                    await self.operation('convert_marketplace',name,**args)
            self.assertTrue((data/'config.json').exists())
            self.assertEqual(self.store.kv_get('personas')['one']['visible_plugins'],[name])
            self.assertEqual(self.store.kv_get(name+':k'),'saved')
            self.assertEqual(self.config.settings.plugins,[name])
            self.runtime.registry.loaded_ids.add(name)
            result = await self.operation('convert_marketplace',name,**args)
            self.assertEqual(result['name'], name)
            self.assertEqual(result['source']['marketplace']['package_id'], target)
            self.assertTrue((data/'config.json').is_file())
            self.assertFalse((self.data_root/'plugins'/target).exists())
            self.assertEqual(self.store.kv_get(name+':k'),'saved')
            self.assertEqual(self.config.settings.plugins,[name])
            self.assertEqual(bool(result['source'].get('development')), opt is not False)
            manifest = self.data_root / 'plugins' / name / 'plugin.json'
            self.assertEqual(json.loads(manifest.read_text())['version'], '2.0.0' if opt is None else '1.0.0')
            if opt is None:
                self.assertEqual(result['source']['path'],str(src))


if __name__ == '__main__':
    unittest.main()
