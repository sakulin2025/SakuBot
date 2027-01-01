import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from sakubot.runtime import Runtime
from sakubot.store import Store
from sakubot.update_check import (FAILURE_TTL, IGNORED_KEY, SUCCESS_TTL, UpdateChecker,
                                  latest_atom_entry, latest_release)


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
        self.assertTrue(first['available'])
        self.assertEqual(first['latest'], {
            'version': '1.1.0',
            'tag': 'v1.1.0',
            'url': 'https://github.com/sakulin2025/SakuBot/releases/tag/v1.1.0',
            'published_at': '2030-01-01T00:00:00Z',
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
