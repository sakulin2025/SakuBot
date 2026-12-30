import tempfile
import unittest
from pathlib import Path

from sakubot.store import Store
from sakubot.update_check import (FAILURE_TTL, IGNORED_KEY, SUCCESS_TTL, UpdateChecker,
                                  latest_release)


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
