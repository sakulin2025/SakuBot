import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from sakubot.runtime import Runtime
from sakubot.runtime_info import local_runtime_version, read_image_runtime_info, runtime_metadata
from sakubot.store import Store
from sakubot.update_check import (FAILURE_TTL, IGNORED_KEY, SUCCESS_TTL, UpdateChecker,
                                  classify_runtime_compatibility, latest_atom_entry,
                                  latest_release, manifest_download_url, parse_release_manifest,
                                  release_asset_url)


def release(tag='v1.1.0', **overrides):
    data = {
        'tag_name': tag,
        'html_url': f'https://github.com/sakulin2025/SakuBot/releases/tag/{tag}',
        'draft': False,
        'prerelease': False,
        'published_at': '2030-01-01T00:00:00Z',
    }
    data.update(overrides)
    return data


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class UpdateCheckTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch('sakubot.update_check.__version__', '1.0.0'))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.addCleanup(self.store.db.close)
        self.clock = Clock()

    def checker(self, request):
        return UpdateChecker(self.store, request=request, clock=self.clock)

    async def test_newer_release_is_reported_and_cached_for_six_hours(self):
        async def request():
            return release('v1.1.0')

        checker = self.checker(request)
        first = await checker.snapshot()
        self.assertEqual(first['current'], '1.0.0')
        self.assertIsInstance(first['current_runtime_version'], int)
        self.assertTrue(first['available'])
        self.assertEqual(first['latest'], {
            'version': '1.1.0',
            'tag': 'v1.1.0',
            'url': 'https://github.com/sakulin2025/SakuBot/releases/tag/v1.1.0',
            'published_at': '2030-01-01T00:00:00Z',
            'runtime_version': None,
            'min_runtime_version': None,
            'update_mode': 'unknown',
            'runtime_upgrade_optional': False,
        })
        calls = []

        async def counted():
            calls.append(1)
            return release('v1.2.0')

        checker._request = counted
        self.clock.now += SUCCESS_TTL - 1
        cached = await checker.snapshot()
        self.assertEqual(cached['latest']['version'], '1.1.0')
        self.assertEqual(calls, [])
        self.clock.now += 1
        refreshed = await checker.snapshot()
        self.assertEqual(refreshed['latest']['version'], '1.2.0')
        self.assertEqual(len(calls), 1)

    async def test_force_refresh_bypasses_success_cache(self):
        calls = []

        async def request():
            calls.append(1)
            return release('v99.0.0')

        checker = self.checker(request)
        await checker.snapshot()
        self.assertEqual(len(calls), 1)
        forced = await checker.snapshot(force=True)
        self.assertEqual(len(calls), 2)
        self.assertTrue(forced['available'])

    async def test_failed_request_is_cached_for_thirty_minutes(self):
        calls = []

        async def request():
            calls.append(1)
            raise RuntimeError('network unavailable')

        checker = self.checker(request)
        first = await checker.snapshot()
        self.assertFalse(first['available'])
        self.assertIsNone(first['latest'])
        self.clock.now += FAILURE_TTL - 1
        await checker.snapshot()
        self.assertEqual(len(calls), 1)
        self.clock.now += 1
        await checker.snapshot()
        self.assertEqual(len(calls), 2)

    async def test_ignore_version_persists_and_newer_release_returns(self):
        async def request():
            return release('v1.1.0')

        checker = self.checker(request)
        self.assertTrue((await checker.snapshot())['available'])
        ignored = await checker.ignore('1.1.0')
        self.assertFalse(ignored['available'])
        self.assertEqual(ignored['ignored_version'], '1.1.0')
        self.assertEqual(self.store.kv_get(IGNORED_KEY), '1.1.0')
        self.assertFalse((await self.checker(request).snapshot())['available'])

        async def newer():
            return release('v1.2.0')

        self.assertTrue((await self.checker(newer).snapshot())['available'])
        with self.assertRaises(ValueError):
            await checker.ignore('1.1')
        with self.assertRaises(ValueError):
            await checker.ignore(None)

    async def test_release_request_falls_back_to_atom_feed(self):
        feed = '''<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <updated>2030-01-02T00:00:00Z</updated>
            <link rel="alternate" href="https://github.com/sakulin2025/SakuBot/releases/tag/v1.2.0"/>
            <title>SakuBot v1.2.0</title>
          </entry>
        </feed>'''

        class FakeClient:
            def __init__(self, response):
                self.response = response

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None):
                return self.response

        api = httpx.Response(403, request=httpx.Request('GET', 'https://api.github.com/test'))
        atom = httpx.Response(200, text=feed, request=httpx.Request('GET', 'https://github.com/feed'))
        checker = self.checker(lambda: None)
        with patch('sakubot.update_check.httpx.AsyncClient', side_effect=[
            FakeClient(api), FakeClient(atom),
        ]):
            entry = await checker._request_release()
        self.assertEqual(entry['tag_name'], 'v1.2.0')
        self.assertEqual(entry['html_url'], 'https://github.com/sakulin2025/SakuBot/releases/tag/v1.2.0')
        self.assertEqual(latest_atom_entry(feed)['tag_name'], 'v1.2.0')

        rate_limited = httpx.Response(403, request=httpx.Request('GET', 'https://api.github.com/test'))
        unavailable = httpx.Response(503, request=httpx.Request('GET', 'https://github.com/feed'))
        with patch('sakubot.update_check.httpx.AsyncClient', side_effect=[
            FakeClient(rate_limited), FakeClient(unavailable),
        ]):
            with self.assertRaisesRegex(RuntimeError, 'GitHub API 请求受限'):
                await checker._request_release()

    async def test_invalid_or_older_releases_are_ignored(self):
        self.assertIsNone(latest_release(release('v1.0.0')))
        self.assertIsNone(latest_release(release('v0.9.0')))
        self.assertIsNone(latest_release(release('v1.1.0-rc.1')))
        self.assertIsNone(latest_release(release('v1.1.0', draft=True)))
        self.assertIsNone(latest_release(release('v1.1.0', prerelease=True)))
        self.assertIsNone(latest_release(release('v1.1.0', html_url='https://example.com/release')))
        self.assertIsNone(latest_release(release(
            'v1.1.0', html_url='https://github.com/other/repo/releases/tag/v1.1.0')))
        self.assertIsNone(latest_release(release(
            'v1.1.0', html_url='https://github.com/sakulin2025/SakuBot/releases/tag/v1.1.0?x=1')))
        self.assertIsNone(latest_release(None))
        valid = latest_release(release('1.2.0'))
        self.assertEqual(valid['version'], '1.2.0')


class UnifiedUpdateCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_system_and_plugin_checks_are_independent(self):
        seen = {}

        class Checker:
            async def snapshot(self, *, force=False):
                seen['system_force'] = force
                raise RuntimeError('system unavailable')

        class Market:
            def __init__(self):
                self.state = {
                    'revision': 4,
                    'checked_at': 10.0,
                    'updates': {'weather': {'version': '1.1.0', 'revision': 1}},
                }

            async def snapshot(self, *, refresh=False):
                seen['market_force'] = refresh
                return {'sources': [{
                    'id': 'official', 'name': 'Official', 'status': 'error', 'error': 'offline',
                }]}

            def update_state(self):
                return self.state

        fake = SimpleNamespace(update_check=Checker(), marketplace=Market())
        result = await Runtime.check_updates(fake, force=True)
        self.assertEqual(seen, {'system_force': True, 'market_force': True})
        self.assertFalse(result['system']['available'])
        self.assertEqual(result['plugins']['available'], 1)
        self.assertEqual(result['plugins']['failed_sources'], [
            {'id': 'official', 'name': 'Official', 'error': 'offline'},
        ])

        class WorkingChecker:
            async def snapshot(self, *, force=False):
                return {
                    'current': '1.0.0',
                    'latest': {'version': '1.1.0'},
                    'available': True,
                    'ignored_version': '',
                }

        class FailingMarket(Market):
            async def snapshot(self, *, refresh=False):
                raise RuntimeError('market unavailable')

        fake = SimpleNamespace(update_check=WorkingChecker(), marketplace=FailingMarket())
        result = await Runtime.check_updates(fake)
        self.assertTrue(result['system']['available'])
        self.assertEqual(result['plugins']['available'], 1)
        self.assertEqual(result['plugins']['error'], 'market unavailable')


class RuntimeVersionAndManifestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch('sakubot.update_check.__version__', '1.0.0'))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp)
        self.addCleanup(self.store.db.close)

    def test_runtime_info_prefers_image_file_over_source(self):
        missing = self.tmp / 'missing.json'
        self.assertIsNone(read_image_runtime_info(missing))
        meta_fallback = runtime_metadata(missing)
        self.assertEqual(meta_fallback['runtime_source'], 'source')
        self.assertGreaterEqual(meta_fallback['runtime_version'], 1)

        info_file = self.tmp / 'runtime-info.json'
        info_file.write_text(json.dumps({
            'schema_version': 1,
            'runtime_version': 7,
            'runtime_fingerprint': 'sha256:abc',
        }), encoding='utf-8')
        self.assertEqual(local_runtime_version(info_file), 7)
        meta_image = runtime_metadata(info_file)
        self.assertEqual(meta_image['runtime_version'], 7)
        self.assertEqual(meta_image['runtime_fingerprint'], 'sha256:abc')
        self.assertEqual(meta_image['runtime_source'], 'image')

        with patch.dict(os.environ, {'SAKUBOT_RUNTIME_INFO': str(info_file)}):
            self.assertEqual(local_runtime_version(), 7)

        info_file.write_text(json.dumps({'runtime_version': True}), encoding='utf-8')
        self.assertIsNone(read_image_runtime_info(info_file))

    def test_release_asset_url_and_manifest_validation(self):
        valid = 'https://github.com/sakulin2025/SakuBot/releases/download/v1.2.0/release-manifest.json'
        self.assertTrue(release_asset_url(valid, tag='v1.2.0'))
        self.assertFalse(release_asset_url(valid, tag='v1.3.0'))
        self.assertFalse(release_asset_url(valid + '?a=1', tag='v1.2.0'))
        self.assertFalse(release_asset_url(
            'https://example.com/sakulin2025/SakuBot/releases/download/v1.2.0/release-manifest.json'))
        self.assertFalse(release_asset_url(
            'https://github.com/sakulin2025/SakuBot/releases/download/v1.2.0/../release-manifest.json'))
        self.assertFalse(release_asset_url(
            'https://github.com/sakulin2025/SakuBot/releases/download/v1.2.0/other.json'))

        self.assertEqual(
            parse_release_manifest({'version': '1.2.0', 'runtime_version': 3, 'min_runtime_version': 2},
                                   expected_version='1.2.0'),
            {'runtime_version': 3, 'min_runtime_version': 2},
        )
        self.assertIsNone(parse_release_manifest(
            {'version': '1.3.0', 'runtime_version': 3, 'min_runtime_version': 2}, expected_version='1.2.0'))
        self.assertIsNone(parse_release_manifest(
            {'version': '1.2.0', 'runtime_version': 2, 'min_runtime_version': 3}, expected_version='1.2.0'))
        self.assertIsNone(parse_release_manifest(
            {'version': '1.2.0', 'runtime_version': True, 'min_runtime_version': 1}, expected_version='1.2.0'))

    def test_classify_runtime_compatibility(self):
        self.assertEqual(
            classify_runtime_compatibility(3, {'runtime_version': 3, 'min_runtime_version': 2}),
            {'runtime_version': 3, 'min_runtime_version': 2, 'update_mode': 'incremental',
             'runtime_upgrade_optional': False},
        )
        self.assertEqual(
            classify_runtime_compatibility(2, {'runtime_version': 3, 'min_runtime_version': 2}),
            {'runtime_version': 3, 'min_runtime_version': 2, 'update_mode': 'incremental',
             'runtime_upgrade_optional': True},
        )
        self.assertEqual(
            classify_runtime_compatibility(1, {'runtime_version': 3, 'min_runtime_version': 2}),
            {'runtime_version': 3, 'min_runtime_version': 2, 'update_mode': 'image_required',
             'runtime_upgrade_optional': False},
        )
        self.assertEqual(
            classify_runtime_compatibility(1, None),
            {'runtime_version': None, 'min_runtime_version': None, 'update_mode': 'unknown',
             'runtime_upgrade_optional': False},
        )

    async def test_update_checker_reads_manifest_and_degrades_gracefully(self):
        asset_url = 'https://github.com/sakulin2025/SakuBot/releases/download/v1.2.0/release-manifest.json'
        rel_with_asset = release('v1.2.0', assets=[{
            'name': 'release-manifest.json',
            'browser_download_url': asset_url,
        }])
        self.assertEqual(manifest_download_url(rel_with_asset, 'v1.2.0'), asset_url)
        self.assertIsNone(manifest_download_url(release('v1.2.0', assets=[]), 'v1.2.0'))

        async def get_release():
            return rel_with_asset

        async def get_manifest(url):
            self.assertEqual(url, asset_url)
            return {'version': '1.2.0', 'runtime_version': 3, 'min_runtime_version': 2}

        checker_inc = UpdateChecker(
            self.store, request=get_release, manifest_request=get_manifest,
            runtime_version_provider=lambda: 2,
        )
        snap = await checker_inc.snapshot()
        self.assertEqual(snap['current_runtime_version'], 2)
        self.assertEqual(snap['latest']['update_mode'], 'incremental')
        self.assertTrue(snap['latest']['runtime_upgrade_optional'])

        checker_req = UpdateChecker(
            self.store, request=get_release, manifest_request=get_manifest,
            runtime_version_provider=lambda: 1,
        )
        snap_req = await checker_req.snapshot()
        self.assertEqual(snap_req['latest']['update_mode'], 'image_required')
        self.assertFalse(snap_req['latest']['runtime_upgrade_optional'])

        async def failing_manifest(_url):
            raise RuntimeError('timeout')

        checker_err = UpdateChecker(
            self.store, request=get_release, manifest_request=failing_manifest,
            runtime_version_provider=lambda: 1,
        )
        snap_err = await checker_err.snapshot()
        self.assertTrue(snap_err['available'])
        self.assertEqual(snap_err['latest']['update_mode'], 'unknown')


class RuntimeFingerprintScriptTests(unittest.TestCase):
    @staticmethod
    def _load_script():
        script_path = Path(__file__).resolve().parent.parent / 'scripts' / 'check-runtime-version.py'
        spec = importlib.util.spec_from_file_location('check_runtime_version', script_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_fingerprint_ignores_frontend_version_bump_and_catches_runtime_change(self):
        mod = self._load_script()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / 'sakubot').mkdir()
            (root / 'frontend').mkdir()
            (root / 'sakubot' / '__init__.py').write_text(
                '__version__ = "1.9.0"\n__runtime_version__ = 1\n__min_runtime_version__ = 1\n',
                encoding='utf-8',
            )
            (root / 'Dockerfile').write_text(
                'ARG BASE_IMAGE=python:3.13-slim\n'
                'FROM ${BASE_IMAGE} AS dependencies\n'
                'RUN apt-get install -y curl\n'
                'FROM dependencies AS runtime-base\n'
                'COPY sakubot ./sakubot\n',
                encoding='utf-8',
            )
            (root / 'requirements.txt').write_text('fastapi>=0.115\n', encoding='utf-8')
            (root / 'requirements.lock').write_text('fastapi==0.115.0\n', encoding='utf-8')
            (root / 'frontend' / 'package.json').write_text(
                json.dumps({'name': 'sakubot', 'version': '1.9.0', 'dependencies': {'vue': '^3.5.0'}}),
                encoding='utf-8',
            )
            (root / 'frontend' / 'package-lock.json').write_text(
                json.dumps({'name': 'sakubot', 'version': '1.9.0', 'packages': {'': {'version': '1.9.0'}}}),
                encoding='utf-8',
            )

            self.assertEqual(mod.main(['--root', str(root), '--update']), 0)
            self.assertEqual(mod.main(['--root', str(root), '--check']), 0)

            # Bumping app version in __init__.py & frontend package files should NOT alter runtime fingerprint
            (root / 'sakubot' / '__init__.py').write_text(
                '__version__ = "1.9.1"\n__runtime_version__ = 1\n__min_runtime_version__ = 1\n',
                encoding='utf-8',
            )
            (root / 'frontend' / 'package.json').write_text(
                json.dumps({'name': 'sakubot', 'version': '1.9.1', 'dependencies': {'vue': '^3.5.0'}}),
                encoding='utf-8',
            )
            (root / 'frontend' / 'package-lock.json').write_text(
                json.dumps({'name': 'sakubot', 'version': '1.9.1', 'packages': {'': {'version': '1.9.1'}}}),
                encoding='utf-8',
            )
            self.assertEqual(mod.main(['--root', str(root), '--check']), 0)

            # Emitting release manifest should include runtime fields and overlay: null
            manifest_path = root / 'out' / 'release-manifest.json'
            self.assertEqual(
                mod.main(['--root', str(root), '--emit-release-manifest', str(manifest_path)]), 0
            )
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            self.assertEqual(manifest['version'], '1.9.1')
            self.assertEqual(manifest['runtime_version'], 1)
            self.assertEqual(manifest['min_runtime_version'], 1)
            self.assertIsNone(manifest['overlay'])

            # Changing runtime dependency must fail --check until acknowledged
            (root / 'requirements.lock').write_text('fastapi==0.116.0\n', encoding='utf-8')
            self.assertEqual(mod.main(['--root', str(root), '--check']), 1)
