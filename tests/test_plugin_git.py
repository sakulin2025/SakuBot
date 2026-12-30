import io
import importlib.metadata
import sys
import zipfile
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot import plugin_dependencies as deps
from sakubot.config import Config
from sakubot.control.operations import redact
from sakubot.control.service import Control
from sakubot.plugin_git import (load_sources, page_rebuild_required, public_source, public_url,
                                resolve_remote_ref, sanitize_output, validate_ref, validate_subdir,
                                validate_url)
from sakubot.runtime import Runtime
from sakubot.store import Store


def git(repo, *args):
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def init_repo(path):
    path.mkdir(parents=True)
    git(path, 'init', '-q', '-b', 'main')
    git(path, 'config', 'user.email', 'test@example.com')
    git(path, 'config', 'user.name', 'Test')
    return path


def commit(repo, message):
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', message)
    return git(repo, 'rev-parse', 'HEAD')


def write_plugin(folder, name='sample_plugin', version='1.0.0', *, prebuilt=True, source=False,
                 body='value = 1', manifest_extra=None, requirements=None, page='<html>ok</html>'):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / '__init__.py').write_text(
        'from sakubot.plugin import Plugin\n'
        'class Extension(Plugin):\n'
        f'    name = {name!r}\n'
        f'    {body}\n',
        encoding='utf-8')
    manifest = {'name': name, 'label': 'Sample', 'version': version}
    if manifest_extra:
        manifest.update(manifest_extra)
    (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
    if requirements is not None:
        (folder / 'requirements.txt').write_text(requirements, encoding='utf-8')
    if source:
        web = folder / 'web'
        (web / 'src').mkdir(parents=True, exist_ok=True)
        (web / 'index.html').write_text(page, encoding='utf-8')
        (web / 'src' / 'main.ts').write_text('export {}\n', encoding='utf-8')
    if prebuilt:
        dist = folder / 'web' / 'dist'
        dist.mkdir(parents=True, exist_ok=True)
        (dist / 'index.html').write_text(page, encoding='utf-8')


class FakeRegistry:
    def __init__(self, runtime):
        self.runtime = runtime
        self.loaded_ids = set()
        self.errors = {}
        self.revision = 'initial'
        self.inflight = {}
        self.fail_next_enable = False

    def loaded(self, identifier):
        return identifier in self.loaded_ids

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
            row = {'name': name, 'label': metadata.get('label', name),
                   'version': metadata.get('version', ''), 'builtin': False}
            if name in sources:
                row['source'] = public_source(sources[name])
            rows.append(row)
        return rows

    async def enable(self, name, start=False):
        if self.fail_next_enable:
            self.fail_next_enable = False
            raise RuntimeError('enable failed')
        self.loaded_ids.add(name)

    async def disable(self, identifier, internal=False):
        self.loaded_ids.discard(identifier)


class PluginGitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, SAKUBOT_DATA=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(directory.name)
        self.enterContext(patch.dict(os.environ, PIP_NO_INDEX='1'))
        self.enterContext(patch.object(deps, 'BUNDLED', self.root / 'wheels'))
        for path in deps.paths(self.root):
            self.addCleanup(lambda p=path: sys.path.remove(p) if p in sys.path else None)
        self.config = Config()
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        registry = FakeRegistry(SimpleNamespace(config=self.config, store=self.store))
        self.runtime = SimpleNamespace(
            config=self.config, store=self.store, registry=registry,
            model=SimpleNamespace(settings=self.config.settings),
            agents=SimpleNamespace(instances={}), sources_started=True)
        registry.runtime = self.runtime
        self.control = Control(self.runtime)
        self.runtime.control = self.control
        self.repo = self.root / 'source' / 'repo'
        init_repo(self.repo)

    def url(self):
        return self.repo.as_uri()

    def wheel(self, name, version='1', requires=''):
        deps.BUNDLED.mkdir(exist_ok=True)
        info = f'{name}-{version}.dist-info'
        with zipfile.ZipFile(deps.BUNDLED / f'{name}-{version}-py3-none-any.whl', 'w') as bundle:
            bundle.writestr(name + '.py', f'version = {version!r}')
            bundle.writestr(info + '/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            bundle.writestr(info + '/METADATA', f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}\n')
            bundle.writestr(info + '/RECORD', ''.join(f'{file},,\n' for file in bundle.namelist()))

    async def test_legacy_unavailable_package_does_not_block_offline_bundles(self):
        self.wheel('saku_bundled')
        write_plugin(self.root / 'plugins' / 'bundled', 'bundled', requirements='saku-bundled')
        write_plugin(self.root / 'plugins' / 'legacy', 'legacy', requirements='saku-absent')
        await deps.restore(self.root, self.store, ('bundled',))
        self.assertEqual(importlib.metadata.version('saku-bundled'), '1')
        self.assertTrue((self.root / 'plugins' / 'legacy').exists())

    async def test_shared_wheels_zip_git_and_offline_cleanup(self):
        self.wheel('saku_leaf')
        self.wheel('saku_top', requires='Requires-Dist: saku-leaf')
        write_plugin(self.repo, 'first_plugin', requirements='saku-top')
        commit(self.repo, 'first')
        await self.control.plugins.install_git(self.url())
        self.assertEqual(importlib.metadata.version('saku-leaf'), '1')
        archive = self.root / 'second.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('plugin.json', '{"name":"second_plugin"}')
            bundle.writestr('__init__.py', '')
            bundle.writestr('requirements.txt', 'saku-leaf')
        await self.control.plugins.import_archive(archive)
        deps.BUNDLED.rename(self.root / 'offline')
        await self.control.plugins.delete('first_plugin', confirm=True)
        self.assertEqual(importlib.metadata.version('saku-leaf'), '1')
        with self.assertRaises(importlib.metadata.PackageNotFoundError):
            importlib.metadata.version('saku-top')
        await self.control.plugins.delete('second_plugin', confirm=True)
        self.assertFalse((self.root / 'plugin_dependencies/.managed').exists())

    async def test_git_upgrade_and_failed_activation_restore_dependencies(self):
        self.wheel('saku_dep')
        self.wheel('saku_dep', '2')
        name = 'dep_example'
        folder = self.repo
        write_plugin(folder, name, requirements='saku-dep==1')
        commit(folder, 'initial')
        await self.control.plugins.install_git(self.url(), enable=True)
        self.assertEqual(importlib.metadata.version('saku-dep'), '1')
        self.addCleanup(sys.modules.pop, 'saku_dep', None)
        self.assertEqual(importlib.import_module('saku_dep').version, '1')
        (folder / 'requirements.txt').write_text('saku-dep==2')
        commit(folder, 'upgrade')
        self.runtime.registry.fail_next_enable = True
        with self.assertRaisesRegex(RuntimeError, 'enable failed'):
            await self.control.plugins.update_git(name)
        self.assertEqual(importlib.metadata.version('saku-dep'), '1')
        await self.control.plugins.update_git(name)
        self.assertEqual(importlib.metadata.version('saku-dep'), '2')
        self.assertEqual(importlib.import_module('saku_dep').version, '2')
        git(folder, 'revert', '--no-edit', 'HEAD')
        await self.control.plugins.update_git(name)
        self.assertEqual(importlib.import_module('saku_dep').version, '1')
        self.assertEqual(importlib.metadata.version('saku-dep'), '1')

    async def test_reject_direct_url_and_core_replacement(self):
        write_plugin(self.repo, 'bad_package', requirements='example @ https://example.invalid/pkg.whl')
        commit(self.repo, 'url')
        with self.assertRaisesRegex(ValueError, 'URL'):
            await self.control.plugins.install_git(self.url())
        (self.repo / 'requirements.txt').write_text('packaging==0.1')
        commit(self.repo, 'conflict')
        with self.assertRaisesRegex(ValueError, '依赖尚未满足'):
            await self.control.plugins.install_git(self.url())
        self.assertFalse((self.root / 'plugins/bad_package').exists())

    async def test_bundled_plugin_tracks_main_and_updates_without_reinstall(self):
        from sakubot import preinstalled
        packages = self.root / 'bundles'
        write_plugin(self.repo, 'qq')
        first = commit(self.repo, 'initial')
        write_plugin(packages / 'qq', 'qq')
        (packages / 'sources.json').write_text(json.dumps({'qq': {
            'url': self.url(), 'ref': 'main', 'ref_kind': 'branch', 'commit': first, 'subdir': ''}}))
        with patch.object(preinstalled, 'PACKAGES', packages), patch.object(preinstalled, 'IDS', ('qq',)):
            preinstalled.bootstrap(self.config, self.store)
            self.assertFalse((await self.control.plugins.check_git('qq'))['update_available'])
            self.store.kv_set('qq:setting', 'keep')
            write_plugin(self.repo, 'qq', version='1.1.0')
            latest = commit(self.repo, 'upgrade')
            self.assertTrue((await self.control.plugins.check_git('qq'))['update_available'])
            self.assertEqual((await self.control.plugins.update_git('qq'))['commit'], latest)
            preinstalled.bootstrap(self.config, self.store)
            self.assertEqual(load_sources(self.store)['qq']['commit'], latest)
            self.assertEqual(self.store.kv_get('qq:setting'), 'keep')
            self.assertFalse((await self.control.plugins.check_git('qq'))['local_modified'])

    async def test_reinstall_missing_bundle_uses_git_and_restores_tracking(self):
        from sakubot import preinstalled
        packages = self.root / 'bundles'
        write_plugin(packages / 'qq', 'qq')
        write_plugin(self.repo, 'qq', version='1.2.0')
        latest = commit(self.repo, 'remote only')
        (packages / 'sources.json').write_text(json.dumps({'qq': {
            'url': self.url(), 'ref': 'main', 'commit': 'b' * 40}}))
        self.store.kv_set(preinstalled.KEY, {'status': 'complete', 'ids': []})
        self.store.kv_set('qq:setting', 'keep')
        with patch.object(preinstalled, 'PACKAGES', packages), patch.object(preinstalled, 'IDS', ('qq',)):
            self.assertTrue(preinstalled.missing(self.config)[0]['installable'])
            op = self.control.submit('plugin.reinstall', {'id': 'qq'})
            self.assertEqual(op, self.control.submit('plugin.reinstall', {'id': 'qq'}))
            result = await self.control.execute(self.control.operations.get(op['operation_id']))
            self.assertFalse(result['enabled'])
            self.assertEqual(preinstalled.missing(self.config), [])
            self.assertEqual(load_sources(self.store)['qq']['commit'], latest)
            self.assertEqual(self.store.kv_get(preinstalled.KEY)['ids'], ['qq'])
            self.assertEqual(self.store.kv_get('qq:setting'), 'keep')
            self.assertFalse((await self.control.plugins.check_git('qq'))['update_available'])
            with self.assertRaisesRegex(ValueError, '已存在'):
                await self.control.execute(self.control.operations.get(op['operation_id']))

    async def test_reinstall_requires_manifest_url_and_correct_identity(self):
        from sakubot import preinstalled
        packages = self.root / 'bundles'
        write_plugin(packages / 'qq', 'qq')
        write_plugin(self.repo, 'other')
        commit(self.repo, 'wrong plugin')
        with patch.object(preinstalled, 'PACKAGES', packages), patch.object(preinstalled, 'IDS', ('qq',)):
            with self.assertRaisesRegex(ValueError, '不属于'):
                self.control.submit('plugin.reinstall', {'id': 'other'})
            with self.assertRaisesRegex(ValueError, '参数无效'):
                self.control.submit('plugin.reinstall', {'id': 'qq', 'url': self.url()})
            for entry in ({}, {'url': ''}, {'url': 'invalid'}):
                (packages / 'sources.json').write_text(json.dumps({'qq': entry}))
                self.assertFalse(preinstalled.missing(self.config)[0]['installable'])
                with self.assertRaisesRegex(ValueError, '无法安装'):
                    self.control.submit('plugin.reinstall', {'id': 'qq'})
            (packages / 'sources.json').write_text(json.dumps({'qq': {'url': self.url()}}))
            op = self.control.submit('plugin.reinstall', {'id': 'qq'})
            with self.assertRaisesRegex(ValueError, '不一致'):
                await self.control.execute(self.control.operations.get(op['operation_id']))
            self.assertFalse(any((self.root / 'plugins').iterdir()))
            self.assertEqual(load_sources(self.store), {})

    async def test_validation_rejects_credentials_options_and_unsafe_paths(self):
        for bad in ('https://user:pass@example.com/repo.git', 'https://token@example.com/repo.git',
                    'https://example.com/repo.git?token=secret', 'https://example.com/repo.git#secret',
                    'ext::sh -c id', 'ext::id', '--upload-pack=id', 'file://user@example.com/tmp/repo',
                    'file://user@localhost/tmp/repo', 'file://remote-host/tmp/repo',
                    'git://user@example.com/repo.git', 'ssh://user:pass@example.com/repo.git',
                    'git@example.com:repo.git?token=secret', 'git@example.com:repo.git#secret'):
            with self.assertRaises(ValueError, msg=bad):
                validate_url(bad)
        self.assertEqual(validate_url('https://example.com/org/repo.git'), 'https://example.com/org/repo.git')
        self.assertEqual(validate_url('ssh://git@example.com/org/repo.git'), 'ssh://git@example.com/org/repo.git')
        self.assertEqual(validate_url('git@example.com:org/repo.git'), 'git@example.com:org/repo.git')
        self.assertEqual(validate_url(self.url()), self.url())
        self.assertEqual(public_url('git@example.com:org/repo.git'), 'example.com:org/repo.git')
        self.assertEqual(public_url('ssh://git@example.com:22/org/repo.git'), 'ssh://example.com:22/org/repo.git')
        self.assertEqual(redact({'url': 'git@example.com:org/repo.git'})['url'], 'example.com:org/repo.git')
        self.assertEqual(redact({'url': 'https://user:pass@example.com/repo.git'})['url'],
                         'https://example.com/repo.git')
        self.assertNotIn('token', sanitize_output('fatal: https://token@example.com/repo.git failed'))
        self.assertEqual(sanitize_output('fatal: git@example.com:org/repo.git failed'),
                         'fatal: example.com:org/repo.git failed')
        for bad in ('-bad', 'main..next', 'a//b', 'refs/heads/main.lock', 'bad ref'):
            with self.assertRaises(ValueError):
                validate_ref(bad)
        for bad in ('/abs', '../escape', 'a/../b', 'a/.git', 'a//b', 'a\\b'):
            with self.assertRaises(ValueError):
                validate_subdir(bad)
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_install', {'url': 'https://token@example.com/repo.git'})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_install', {'url': self.url(), 'ref': '-bad'})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_install', {'url': self.url(), 'subdir': '../bad'})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_install', {'url': self.url(), 'enable': 'yes'})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_install', {'url': self.url(), 'unknown': True})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_update', {'id': 'Bad'})
        with self.assertRaises(ValueError):
            self.control.submit('plugin.git_update', {'id': 'sample_plugin', 'url': self.url()})
        self.assertEqual(self.store.rows('SELECT id FROM system_operations'), [])

        receipt = self.control.submit('plugin.git_install', {
            'url': 'ssh://git@example.com/org/repo.git', 'ref': 'main'})
        self.assertEqual(receipt['status'], 'queued')
        operation = self.control.operations.get(receipt['operation_id'])
        self.assertEqual(operation['payload']['url'], 'ssh://example.com/org/repo.git')
        self.assertNotIn('git@', operation['payload']['url'])
        private = self.control.operations.get(receipt['operation_id'], private=True)
        self.assertEqual(private['payload']['url'], 'ssh://git@example.com/org/repo.git')

    async def test_resolve_default_branch_tag_commit_and_install_defaults_disabled(self):
        write_plugin(self.repo, 'sample_plugin', '1.0.0', body='value = 1')
        first = commit(self.repo, 'first')
        git(self.repo, 'tag', 'v1')
        (self.repo / '__init__.py').write_text(
            'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name = "sample_plugin"\n    value = 2\n')
        second = commit(self.repo, 'second')
        default = await resolve_remote_ref(self.url(), '')
        self.assertEqual(default, {'ref': 'main', 'ref_kind': 'branch', 'commit': second})
        tag = await resolve_remote_ref(self.url(), 'v1')
        self.assertEqual(tag, {'ref': 'v1', 'ref_kind': 'tag', 'commit': first})
        sha = await resolve_remote_ref(self.url(), first)
        self.assertEqual(sha, {'ref': first, 'ref_kind': 'commit', 'commit': first})
        with self.assertRaises(ValueError):
            await resolve_remote_ref(self.url(), 'missing-ref')

        result = await self.control.plugins.install_git(self.url())
        self.assertTrue(result['installed'])
        self.assertFalse(result['enabled'])
        self.assertEqual(result['name'], 'sample_plugin')
        self.assertEqual(result['ref'], 'main')
        self.assertEqual(result['ref_kind'], 'branch')
        self.assertEqual(result['commit'], second)
        self.assertEqual(result['subdir'], '')
        self.assertEqual(result['source']['page']['mode'], 'prebuilt')
        self.assertFalse(self.runtime.registry.loaded('sample_plugin'))
        self.assertNotIn('sample_plugin', self.config.settings.plugins)
        program = self.root / 'plugins' / 'sample_plugin'
        self.assertTrue((program / '__init__.py').is_file())
        record = load_sources(self.store)['sample_plugin']
        self.assertEqual(record['commit'], second)
        self.assertEqual(record['ref'], 'main')

        git(self.repo, 'checkout', '-qb', 'next')
        (self.repo / '__init__.py').write_text(
            'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name = "sample_plugin"\n    value = 3\n')
        next_commit = commit(self.repo, 'next')
        git(self.repo, 'symbolic-ref', 'HEAD', 'refs/heads/next')
        checked = await self.control.plugins.check_git('sample_plugin')
        self.assertEqual(checked['remote_commit'], second)
        self.assertFalse(checked['update_available'])
        self.assertNotEqual(next_commit, checked['remote_commit'])
        catalog = {row['name']: row for row in self.runtime.registry.installed_catalog()}
        self.assertEqual(catalog['sample_plugin']['source']['type'], 'git')
        self.assertEqual(catalog['sample_plugin']['source']['commit'], second)

        git(self.repo, 'checkout', 'main')
        (self.repo / '__init__.py').write_text(
            'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name = "sample_plugin"\n    value = 4\n')
        third = commit(self.repo, 'third')
        checked = await self.control.plugins.check_git('sample_plugin')
        self.assertEqual(checked['remote_commit'], third)
        self.assertTrue(checked['update_available'])

    async def test_subdir_autodetect_multiple_and_tag_install(self):
        write_plugin(self.repo / 'pkg', 'nested_plugin', '1.0.0')
        (self.repo / 'README.md').write_text('repo\n')
        nested_commit = commit(self.repo, 'nested')
        result = await self.control.plugins.install_git(self.url())
        self.assertEqual(result['name'], 'nested_plugin')
        self.assertEqual(result['subdir'], 'pkg')
        self.assertEqual(result['commit'], nested_commit)

        multi = self.root / 'source' / 'multi'
        init_repo(multi)
        write_plugin(multi / 'one', 'first_plugin', '1.0.0')
        write_plugin(multi / 'two', 'second_plugin', '1.0.0')
        commit(multi, 'two plugins')
        with self.assertRaisesRegex(ValueError, '多个插件包'):
            await self.control.plugins.install_git(multi.as_uri())
        with self.assertRaisesRegex(ValueError, '同名插件已存在'):
            await self.control.plugins.install_git(self.url(), subdir='pkg')

        tag_repo = self.root / 'source' / 'tag-repo'
        init_repo(tag_repo)
        write_plugin(tag_repo, 'tag_plugin', '1.0.0', body='value = 1')
        tagged = commit(tag_repo, 'tagged')
        git(tag_repo, 'tag', '-a', 'v1.0', '-m', 'release')
        (tag_repo / '__init__.py').write_text(
            'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name = "tag_plugin"\n    value = 9\n')
        commit(tag_repo, 'later')
        tagged_result = await self.control.plugins.install_git(tag_repo.as_uri(), ref='v1.0')
        self.assertEqual(tagged_result['ref_kind'], 'tag')
        self.assertEqual(tagged_result['ref'], 'v1.0')
        self.assertEqual(tagged_result['commit'], tagged)
        checked = await self.control.plugins.check_git('tag_plugin')
        self.assertEqual(checked['remote_commit'], tagged)
        self.assertFalse(checked['update_available'])

    async def test_install_enable_failure_cleans_up_and_enable_success_persists(self):
        write_plugin(self.repo, 'enable_plugin', '1.0.0')
        commit(self.repo, 'first')
        self.runtime.registry.fail_next_enable = True
        with self.assertRaisesRegex(RuntimeError, 'enable failed'):
            await self.control.plugins.install_git(self.url(), enable=True)
        self.assertFalse((self.root / 'plugins' / 'enable_plugin').exists())
        self.assertNotIn('enable_plugin', load_sources(self.store))
        self.assertNotIn('enable_plugin', self.config.settings.plugins)
        self.assertFalse(self.runtime.registry.loaded('enable_plugin'))

        result = await self.control.plugins.install_git(self.url(), enable=True)
        self.assertTrue(result['enabled'])
        self.assertTrue(self.runtime.registry.loaded('enable_plugin'))
        self.assertIn('enable_plugin', self.config.settings.plugins)
        reopened = Config()
        self.assertIn('enable_plugin', reopened.settings.plugins)

    async def test_package_validation_rejects_dependencies_requires_symlinks_and_syntax(self):
        write_plugin(self.repo, 'deps_plugin', '1.0.0', requirements='not-a-real-package-xyz>=1\n')
        commit(self.repo, 'deps')
        with self.assertRaisesRegex(ValueError, '依赖尚未满足'):
            await self.control.plugins.install_git(self.url())

        incompatible = self.root / 'source' / 'incompatible'
        init_repo(incompatible)
        write_plugin(incompatible, 'requires_plugin', '1.0.0',
                     manifest_extra={'requires': {'sakubot': '>=999.0.0'}})
        commit(incompatible, 'requires')
        with self.assertRaisesRegex(ValueError, '插件要求 SakuBot'):
            await self.control.plugins.install_git(incompatible.as_uri())

        syntax = self.root / 'source' / 'syntax'
        init_repo(syntax)
        write_plugin(syntax, 'syntax_plugin', '1.0.0')
        (syntax / 'broken.py').write_text('def broken(:\n')
        commit(syntax, 'syntax')
        with self.assertRaisesRegex(ValueError, 'Python 语法错误'):
            await self.control.plugins.install_git(syntax.as_uri())

        link = self.root / 'source' / 'link'
        init_repo(link)
        write_plugin(link, 'link_plugin', '1.0.0')
        os.symlink('/etc/hosts', link / 'linked.txt')
        commit(link, 'symlink')
        with self.assertRaisesRegex(ValueError, '符号链接'):
            await self.control.plugins.install_git(link.as_uri())

        outside = self.root / 'outside-package'
        write_plugin(outside, 'outside_plugin', '1.0.0')
        link_parent = self.root / 'source' / 'link-parent'
        init_repo(link_parent)
        os.symlink(str(outside), link_parent / 'escape')
        commit(link_parent, 'symlink parent')
        with self.assertRaisesRegex(ValueError, '符号链接'):
            await self.control.plugins.install_git(link_parent.as_uri(), subdir='escape')

        bad_encoding = self.root / 'source' / 'bad-encoding'
        init_repo(bad_encoding)
        write_plugin(bad_encoding, 'encoding_plugin', '1.0.0')
        (bad_encoding / 'requirements.txt').write_bytes(b'\xff\xfe')
        commit(bad_encoding, 'encoding')
        with self.assertRaisesRegex(ValueError, '编码无效'):
            await self.control.plugins.install_git(bad_encoding.as_uri())

        limits = self.root / 'source' / 'limits'
        init_repo(limits)
        write_plugin(limits, 'limit_plugin', '1.0.0')
        (limits / 'extra-a.txt').write_text('a')
        (limits / 'extra-b.txt').write_text('b')
        commit(limits, 'limits')
        with patch('sakubot.plugin_git.MAX_FILES', 2):
            with self.assertRaisesRegex(ValueError, '文件数'):
                await self.control.plugins.install_git(limits.as_uri())
        with patch('sakubot.plugin_git.MAX_EXPANDED', 10):
            with self.assertRaisesRegex(ValueError, '体积'):
                await self.control.plugins.install_git(limits.as_uri())

        for name, message in (('office', 'ID 无效或与系统能力重名'), ('team', '插件功能已移除')):
            conflict = self.root / 'source' / ('conflict-' + name)
            init_repo(conflict)
            write_plugin(conflict, name, '1.0.0')
            commit(conflict, 'conflict')
            with self.assertRaisesRegex(ValueError, message):
                await self.control.plugins.install_git(conflict.as_uri())

    async def test_manual_check_sdk_rebuild_and_update_stages_before_replacing(self):
        write_plugin(self.repo, 'page_plugin', '1.0.0', prebuilt=True, source=True)
        commit(self.repo, 'source page')
        built = []

        async def build_page(web, log=None):
            built.append(web)
            dist = web / 'dist'
            dist.mkdir(parents=True, exist_ok=True)
            (dist / 'index.html').write_text('<html>sdk ' + str(len(built)) + '</html>')
            return 'sdk'

        with patch('sakubot.plugin_git.build_page', build_page), \
                patch('sakubot.plugin_git.sdk_version', return_value='sdk-1'):
            result = await self.control.plugins.install_git(self.url(), enable=True)
            self.assertEqual(result['source']['page']['mode'], 'source')
            record = load_sources(self.store)['page_plugin']
            self.assertEqual(record['page']['sdk_version'], 'sdk-1')
            self.assertEqual(len(built), 1)
            self.assertIn('plugin-git-', str(built[0]))
            old_program = self.root / 'plugins' / 'page_plugin'
            old_hash = record['program_hash']
            self.assertTrue((old_program / 'web' / 'dist' / 'index.html').is_file())
            self.assertIn('sdk 1', (old_program / 'web' / 'dist' / 'index.html').read_text())

        with patch('sakubot.plugin_git.build_page', build_page), \
                patch('sakubot.plugin_git.sdk_version', return_value='sdk-2'):
            checked = await self.control.plugins.check_git('page_plugin')
            self.assertFalse(checked['update_available'])
            self.assertTrue(checked['sdk_changed'])
            self.assertTrue(checked['page_rebuild_required'])
            self.assertEqual(checked['sdk_version'], 'sdk-1')
            self.assertEqual(checked['current_sdk_version'], 'sdk-2')
            self.assertTrue(page_rebuild_required(record, 'sdk-2'))

        async def failing_build(web, log=None):
            raise RuntimeError('build failed')

        with patch('sakubot.plugin_git.build_page', failing_build), \
                patch('sakubot.plugin_git.sdk_version', return_value='sdk-2'):
            with self.assertRaisesRegex(RuntimeError, 'build failed'):
                await self.control.plugins.update_git('page_plugin')
            self.assertEqual(load_sources(self.store)['page_plugin']['program_hash'], old_hash)
            self.assertEqual(load_sources(self.store)['page_plugin']['page']['sdk_version'], 'sdk-1')
            self.assertTrue(self.runtime.registry.loaded('page_plugin'))

        with patch('sakubot.plugin_git.build_page', build_page), \
                patch('sakubot.plugin_git.sdk_version', return_value='sdk-2'):
            updated = await self.control.plugins.update_git('page_plugin')
            self.assertTrue(updated['updated'])
            self.assertEqual(updated['commit'], result['commit'])
            self.assertEqual(updated['page']['sdk_version'], 'sdk-2')
            self.assertTrue(self.runtime.registry.loaded('page_plugin'))
            record = load_sources(self.store)['page_plugin']
            self.assertEqual(record['page']['sdk_version'], 'sdk-2')
            self.assertTrue(all('plugin-git-update-' in str(path) for path in built[1:]))
            checked = await self.control.plugins.check_git('page_plugin')
            self.assertFalse(checked['sdk_changed'])

    async def test_update_preserves_data_detects_requirements_mismatch_and_rolls_back(self):
        write_plugin(self.repo, 'update_plugin', '1.0.0', body='value = 1',
                     requirements='packaging>=20\n')
        first = commit(self.repo, 'first')
        await self.control.plugins.install_git(self.url(), enable=True)
        self.assertTrue(self.runtime.registry.loaded('update_plugin'))
        data_folder = self.root / 'plugin_data' / 'update_plugin'
        data_folder.mkdir(parents=True, exist_ok=True)
        (data_folder / 'note.txt').write_text('keep me')
        self.store.kv_set('update_plugin:setting', {'keep': True})

        no_update = await self.control.plugins.update_git('update_plugin')
        self.assertFalse(no_update['updated'])
        self.assertEqual(no_update['message'], '已是最新版本')

        write_plugin(self.repo, 'update_plugin', '1.1.0', body='value = 2',
                     requirements='not-a-real-package-xyz>=1\n')
        commit(self.repo, 'missing dependency')
        with self.assertRaisesRegex(ValueError, '依赖尚未满足'):
            await self.control.plugins.update_git('update_plugin')
        self.assertEqual(load_sources(self.store)['update_plugin']['commit'], first)
        self.assertIn('value = 1', (self.root / 'plugins' / 'update_plugin' / '__init__.py').read_text())
        self.assertTrue(self.runtime.registry.loaded('update_plugin'))

        write_plugin(self.repo, 'update_plugin', '1.1.0', body='value = 2',
                     requirements='packaging>=21\n')
        second = commit(self.repo, 'second')
        checked = await self.control.plugins.check_git('update_plugin')
        self.assertTrue(checked['update_available'])
        self.assertEqual(checked['remote_commit'], second)
        updated = await self.control.plugins.update_git('update_plugin')
        self.assertTrue(updated['updated'])
        self.assertEqual(updated['commit'], second)
        self.assertEqual(updated['previous_commit'], first)
        self.assertTrue(updated['enabled'])
        self.assertTrue(updated['dependencies_changed'])
        self.assertTrue(self.runtime.registry.loaded('update_plugin'))
        self.assertEqual((data_folder / 'note.txt').read_text(), 'keep me')
        self.assertEqual(self.store.kv_get('update_plugin:setting'), {'keep': True})
        program = self.root / 'plugins' / 'update_plugin'
        self.assertIn('value = 2', (program / '__init__.py').read_text())
        self.assertEqual(load_sources(self.store)['update_plugin']['commit'], second)
        self.assertIn('update_plugin', self.config.settings.plugins)

        write_plugin(self.repo, 'other_name', '1.2.0', body='value = 3')
        commit(self.repo, 'renamed')
        with self.assertRaisesRegex(ValueError, 'name 与当前插件不一致'):
            await self.control.plugins.update_git('update_plugin')
        self.assertIn('value = 2', program.joinpath('__init__.py').read_text())
        self.assertEqual(load_sources(self.store)['update_plugin']['commit'], second)

        write_plugin(self.repo, 'update_plugin', '1.2.0', body='value = 4',
                     requirements='packaging>=21\n')
        fourth = commit(self.repo, 'fourth')
        self.runtime.registry.fail_next_enable = True
        with self.assertRaisesRegex(RuntimeError, 'enable failed'):
            await self.control.plugins.update_git('update_plugin')
        self.assertIn('value = 2', program.joinpath('__init__.py').read_text())
        record = load_sources(self.store)['update_plugin']
        self.assertEqual(record['commit'], second)
        self.assertNotEqual(record['commit'], fourth)
        self.assertTrue(self.runtime.registry.loaded('update_plugin'))
        self.assertIn('update_plugin', self.config.settings.plugins)
        self.assertEqual(self.store.kv_get('update_plugin:setting'), {'keep': True})

        (program / '__init__.py').write_text((program / '__init__.py').read_text() + '\n# local edit\n')
        with patch('sakubot.plugin_git.build_page', side_effect=AssertionError('no page build')):
            checked = await self.control.plugins.check_git('update_plugin')
            self.assertTrue(checked['local_modified'])
            self.assertTrue(checked['update_available'])
            repaired = await self.control.plugins.update_git('update_plugin', confirm=True, check_token=checked['check_token'])
            self.assertTrue(repaired['updated'])
            self.assertEqual(repaired['commit'], fourth)
            self.assertNotIn('# local edit', (program / '__init__.py').read_text())

        (program / '__init__.py').write_text((program / '__init__.py').read_text() + '\n# second local edit\n')
        checked = await self.control.plugins.check_git('update_plugin')
        self.assertTrue(checked['local_modified'])
        self.assertFalse(checked['update_available'])
        repaired = await self.control.plugins.update_git('update_plugin', confirm=True, check_token=checked['check_token'])
        self.assertTrue(repaired['updated'])
        self.assertEqual(repaired['commit'], fourth)
        self.assertNotIn('# second local edit', (program / '__init__.py').read_text())
        checked = await self.control.plugins.check_git('update_plugin')
        self.assertFalse(checked['local_modified'])

    async def test_switch_fork_and_reject_stale_and_dirty_checks(self):
        plugins = self.control.plugins
        name = 'sample_plugin'
        write_plugin(self.repo)
        base = commit(self.repo, 'initial')
        await plugins.install_git(self.url())
        fork = self.root / 'fork'
        git(self.repo, 'clone', '-q', str(self.repo), str(fork))
        git(fork, 'config', 'user.email', 'test@example.com')
        git(fork, 'config', 'user.name', 'Test')
        git(fork, 'checkout', '-b', 'dev')
        target = dict(mode='custom', url=fork.as_uri(), ref='dev')
        same = await plugins.check_git(name, target)
        self.assertEqual(same['relation'], 'same')
        self.assertFalse(same['warnings'])
        write_plugin(fork, version='2.0.0')
        latest = commit(fork, 'second')
        with self.assertRaisesRegex(ValueError, '重新检查'):
            await plugins.update_git(name, target=target, check_token=same['check_token'])
        check = await plugins.check_git(name, target)
        self.assertEqual((check['relation'], check['ahead'], check['behind']), ('ahead', 1, 0))
        local = self.root / 'plugins' / name / 'extra.txt'
        local.write_text('local')
        with self.assertRaisesRegex(ValueError, '重新检查'):
            await plugins.update_git(name, target=target, check_token=check['check_token'], confirm=True)
        check = await plugins.check_git(name, target)
        with self.assertRaisesRegex(ValueError, '确认风险'):
            await plugins.update_git(name, target=target, force=True, check_token=check['check_token'])
        self.assertTrue(local.exists())
        receipt = self.control.submit('plugin.git_switch', dict(id=name, **target,
                                      confirm=True, check_token=check['check_token']))
        result = await self.control.execute(self.control.operations.get(receipt['operation_id'], private=True))
        self.assertEqual(result['commit'], latest)
        self.assertEqual(result['source']['ref'], 'dev')
        self.assertFalse(local.exists())
        old = dict(mode='custom', url=self.url(), ref='main')
        check = await plugins.check_git(name, old)
        self.assertEqual((check['relation'], check['behind']), ('behind', 1))
        self.assertEqual(check['remote_commit'], base)
        self.assertFalse(check['update_available'])
        write_plugin(self.repo, version='3.0.0')
        commit(self.repo, 'split')
        check = await plugins.check_git(name, old)
        self.assertEqual((check['relation'], check['ahead'], check['behind']), ('diverged', 1, 1))
        self.assertTrue(check['warnings'])
        independent = init_repo(self.root / 'independent')
        write_plugin(independent, version='4.0.0')
        commit(independent, 'other')
        other = await plugins.check_git(name, dict(mode='custom', url=independent.as_uri()))
        self.assertEqual(other['relation'], 'unrelated')
        self.assertTrue(other['warnings'])

    async def test_preinstalled_dev_and_official_restore(self):
        from sakubot import preinstalled
        plugins = self.control.plugins
        write_plugin(self.repo, 'qq')
        first = commit(self.repo, 'first')
        git(self.repo, 'branch', 'dev')
        bundle = {'qq': dict(url=self.url(), ref='main', ref_kind='branch', subdir='', commit=first)}
        with patch.object(preinstalled, 'repository_manifest', return_value=bundle), patch.object(preinstalled, 'IDS', ('qq',)):
            await plugins.install_git(self.url(), 'dev', enable=True)
            check = await plugins.check_git('qq')
            self.assertEqual(check['source']['active'], 'dev')
            self.assertEqual(check['source']['official']['ref'], 'main')
            self.assertFalse(preinstalled.missing(self.config))
            with self.assertRaises(ValueError):
                await plugins.check_git('qq', dict(mode='official', url=self.url(), ref='dev'))
            with self.assertRaises(ValueError):
                await plugins.set_dev('qq')
            write_plugin(self.repo, 'qq', version='2.0.0')
            latest = commit(self.repo, 'new official')
            target = dict(mode='official')
            check = await plugins.check_git('qq', target)
            self.runtime.registry.fail_next_enable = True
            with self.assertRaisesRegex(RuntimeError, 'enable failed'):
                await plugins.update_git('qq', target=target, check_token=check['check_token'])
            self.assertEqual(load_sources(self.store)['qq']['ref'], 'dev')
            result = await plugins.update_git('qq', target=target, check_token=check['check_token'])
            self.assertEqual(result['commit'], latest)
            self.assertEqual(result['source']['dev']['ref'], 'dev')
            self.assertEqual(result['source']['active'], 'official')
            self.assertTrue(result['enabled'])
            await plugins.set_dev('qq')
            await plugins.set_dev('qq', dict(url=self.url(), ref='dev'))
            target = dict(mode='dev')
            check = await plugins.check_git('qq', target)
            self.assertEqual(check['relation'], 'behind')
            with self.assertRaisesRegex(ValueError, '确认风险'):
                await plugins.update_git('qq', target=target, check_token=check['check_token'])
            result = await plugins.update_git('qq', target=target, check_token=check['check_token'], confirm=True)
            self.assertEqual(result['commit'], first)
            self.assertEqual(result['source']['active'], 'dev')
            self.assertFalse(preinstalled.missing(self.config))
            await plugins.delete('qq', confirm=True)
            self.assertEqual(preinstalled.reinstall_source(self.config, 'qq'), (self.url(), 'main', ''))

    async def test_delete_clears_git_source(self):
        write_plugin(self.repo, 'cleanup_plugin', '1.0.0')
        commit(self.repo, 'first')
        await self.control.plugins.install_git(self.url())
        self.assertIn('cleanup_plugin', load_sources(self.store))
        with self.assertRaisesRegex(ValueError, '请确认删除插件'):
            await self.control.plugins.delete('cleanup_plugin')
        deleted = await self.control.plugins.delete('cleanup_plugin', confirm=True)
        self.assertTrue(deleted['deleted'])
        self.assertNotIn('cleanup_plugin', load_sources(self.store))
        catalog = {row['name']: row for row in self.runtime.registry.installed_catalog()}
        self.assertNotIn('cleanup_plugin', catalog)

        self.assertFalse((self.root / 'plugin_revisions').exists())
        self.assertFalse((self.root / 'plugin_projects').exists())


class SystemControlPluginToolsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, SAKUBOT_DATA=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(directory.name)
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(Config(), self.store)
        self.runtime.registry.runtime = self.runtime
        await self.runtime.registry.enable('system_control')

    async def test_system_plugins_actions_schema_docs_and_dispatch(self):
        actions = ['list', 'scan', 'enable', 'disable', 'reload', 'delete',
                   'import', 'export', 'git_install', 'git_check', 'git_update', 'git_switch',
                   'git_set_dev', 'git_remove_dev', 'git_unbind_marketplace']
        tool = self.runtime.registry.tools['system_plugins']
        self.assertNotIn('plugin_project', self.runtime.registry.tools)
        self.assertEqual(tool.exposure, 'internal')
        self.assertEqual(tool.audience, 'main')
        self.assertEqual(tool.parameters['properties']['action']['enum'], actions)
        for name in ('url', 'ref', 'subdir', 'path', 'include_data', 'enable', 'force', 'confirm', 'purge'):
            self.assertIn(name, tool.parameters['properties'])

        record = self.runtime.skills.read('system_control.system-control')
        self.assertEqual(record['functions']['system_plugins']['parameters'], tool.parameters)
        self.assertIn('git_install', record['body'])
        self.assertIn('git_check', record['body'])
        self.assertIn('include_data', record['body'])
        skill_doc = json.loads(self.runtime.skills.read_file(
            'system_control.system-control', 'references/operations.json', limit=500)['content'])
        tool_doc = json.loads((Path(__file__).resolve().parents[1] / 'sakubot/system/system_control/'
                               'tool_documentation.json').read_text(encoding='utf-8'))
        self.assertEqual(skill_doc['system_plugins'], tool_doc['system_plugins'])
        self.assertEqual(list(skill_doc['system_plugins']['actions']), actions)

        plugin = next(item for item in self.runtime.registry.plugins if item.id == 'system_control')
        calls = []

        class FakePlugins:
            async def check_git(self, identifier, target=None):
                return {'name': identifier, 'update_available': True}

        class FakeControl:
            plugins = FakePlugins()

            def submit(self, action, payload, invocation=None):
                calls.append((action, payload, invocation))
                return {'operation_id': 'op-1', 'status': 'queued'}

        fake = FakeControl()
        self.runtime.control = fake
        checked = await plugin.plugins_tool(None, {'action': 'git_check', 'id': 'demo'})
        self.assertEqual(checked, {'name': 'demo', 'update_available': True})
        await plugin.plugins_tool(None, {'action': 'git_install', 'url': 'https://example.com/repo.git',
                                         'ref': 'main', 'subdir': 'pkg', 'enable': True, 'path': '/ignored.zip'})
        await plugin.plugins_tool(None, {'action': 'git_update', 'id': 'demo', 'force': True,
                                         'url': 'https://example.com/other.git'})
        await plugin.plugins_tool(None, {'action': 'import', 'path': '/data/workspace/artifacts/demo.zip',
                                         'include_data': True})
        await plugin.plugins_tool(None, {'action': 'export', 'id': 'demo', 'include_data': True})
        await plugin.plugins_tool(None, {'action': 'disable', 'id': 'demo', 'force': True})
        await plugin.plugins_tool(None, {'action': 'git_unbind_marketplace', 'id': 'demo', 'confirm': True})
        self.assertEqual(calls, [
            ('plugin.git_install', {'url': 'https://example.com/repo.git', 'ref': 'main', 'subdir': 'pkg', 'enable': True}, None),
            ('plugin.git_update', {'id': 'demo', 'force': True}, None),
            ('plugin.import', {'path': '/data/workspace/artifacts/demo.zip', 'include_data': True}, None),
            ('plugin.export', {'id': 'demo', 'include_data': True}, None),
            ('plugin.toggle', {'id': 'demo', 'force': True, 'enabled': False}, None),
            ('plugin.git_unbind_marketplace', {'id': 'demo', 'confirm': True}, None),
        ])
