import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from sakubot.automation.sources import Sources


class TriggerSubscriptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SimpleNamespace(log=Mock())
        self.registry = SimpleNamespace(availability=lambda owner: {'available': True})
        self.consumer = {
            'id': 'binding', 'source': 'demo.changed.*',
            'source_params': {}, 'enabled': True, 'eligible': True,
        }
        self.consumers = [self.consumer]
        self.tasks = []
        service = SimpleNamespace(
            runtime=SimpleNamespace(registry=self.registry, store=self.store),
            repo=SimpleNamespace(list=lambda kind: []),
            trigger_consumers=lambda: self.consumers,
            spawn=self.spawn,
        )
        self.sources = Sources(service)

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    async def asyncTearDown(self):
        for task in self.tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def declare(self, subscribe):
        self.sources.declare('demo', 'changed.*', 'Change', None, None, subscribe=subscribe)

    async def test_detach_revokes_callback_before_cleanup_finishes(self):
        callbacks = []
        cleaned = asyncio.Event()

        async def subscribe(params, emit):
            callbacks.append(emit)
            return cleaned.set

        self.declare(subscribe)
        self.sources.emit = AsyncMock(return_value=[{'status': 'queued'}])
        await self.sources.reconcile()
        await self.tasks[0]
        old_emit, = callbacks
        self.assertEqual(await old_emit({'value': 1}, topic='changed.entity'), [{'status': 'queued'}])

        self.consumers = []
        await self.sources.reconcile()
        self.assertEqual(await old_emit({'value': 2}, topic='changed.entity'), [])
        self.sources.emit.assert_awaited_once()
        await self.tasks[1]
        self.assertTrue(cleaned.is_set())

    async def test_old_start_failure_does_not_remove_replacement_for_same_key(self):
        cancelled = asyncio.Event()
        release_old = asyncio.Event()
        callbacks = []

        async def subscribe(params, emit):
            callbacks.append(emit)
            if len(callbacks) == 1:
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release_old.wait()
                    raise RuntimeError('superseded subscription failed')
            return lambda: None

        self.declare(subscribe)
        await self.sources.reconcile()
        await asyncio.sleep(0)
        old_task = self.tasks[0]
        self.consumers = []
        await self.sources.reconcile()
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        try:
            self.consumers = [self.consumer]
            await self.sources.reconcile()
            key, = self.sources.active
            replacement = self.sources.active[key]
            await replacement['task']
        finally:
            release_old.set()
        await old_task

        self.assertIs(self.sources.active[key], replacement)
        self.assertNotIn(key, self.sources.retry)
        self.sources.emit = AsyncMock(return_value=[{'status': 'queued'}])
        self.assertEqual(await callbacks[0]({}, topic='changed.entity'), [])
        self.assertEqual(await callbacks[1]({}, topic='changed.entity'), [{'status': 'queued'}])
        self.sources.emit.assert_awaited_once()

    async def test_overlapping_wildcards_create_a_subscription(self):
        subscribe = Mock(return_value=None)
        self.declare(subscribe)
        self.consumer['source'] = 'demo.*.sensor.temperature'
        await self.sources.reconcile()
        await self.tasks[0]
        subscribe.assert_called_once()
        self.consumer['source'] = 'different.*.sensor.temperature'
        await self.sources.reconcile()
        self.assertFalse(self.sources.active)
