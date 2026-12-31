import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sakubot.console_state import ConsoleState
from sakubot.control.operations import Operations
from sakubot.store import Store


class TaskTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name))
        self.addCleanup(self.store.db.close)
        self.state = ConsoleState()
        self.tasks = Operations(self.store, 'boot', self.state)

    def test_shared_queue(self):
        op = self.tasks.create('plugin.marketplace_install', {'id': 'test', 'api_token': 'private'})
        with self.tasks.start('sample', '同步') as task:
            task.progress(40, '读取')
            self.assertEqual(self.state.values['systemTasks'][0]['progress'], 40)
            self.assertNotIn('private', str(self.state.values))
            self.tasks.cancel(op['id'])
        task.error('late')
        self.assertEqual(self.state.values['systemTasks'], [])
        self.assertEqual([x['status'] for x in self.tasks.history()], ['done', 'cancelled'])

    def test_failure_and_unload(self):
        with self.assertRaises(ValueError):
            with self.tasks.start('a', 'test') as task:
                task.progress(101)
        self.tasks.start('b', 'test')
        self.tasks.interrupt_owner('b')
        self.tasks.start('c', 'test')
        Operations(self.store, 'new', self.state)
        self.assertEqual([x['status'] for x in self.tasks.history()], ['interrupted', 'interrupted', 'failed'])

    async def test_stream(self):
        packets = asyncio.Queue()
        async def auth():
            return {'token': 'test'}
        socket = SimpleNamespace(headers={}, accept=lambda: asyncio.sleep(0), receive_json=auth,
                                 send_json=packets.put)
        stream = asyncio.create_task(self.state.stream(socket, SimpleNamespace(token='test')))
        try:
            self.assertEqual((await asyncio.wait_for(packets.get(), 1))['type'], 'snapshot')
            self.state.set('key', 4)
            self.assertEqual(await asyncio.wait_for(packets.get(), 1), {'type':'set','key':'key','value':4})
            self.state.remove('key')
            self.assertEqual((await asyncio.wait_for(packets.get(), 1))['type'], 'remove')
        finally:
            stream.cancel()
            await asyncio.gather(stream, return_exceptions=True)
        self.assertFalse(self.state.listeners)

    def test_inbox_read_and_retry(self):
        payload = {'id':'example', 'api_token':'private'}
        old = self.tasks.create('plugin.marketplace_install', payload)
        self.tasks.update(old['id'], 'failed', error='offline')
        self.tasks = Operations(self.store, 'second', self.state)
        self.assertTrue(self.state.values['taskInbox'][0]['retryable'])
        self.assertNotIn('private', str(self.state.values))
        new = self.tasks.retry(old['id'], self.tasks.create)
        with self.assertRaises(ValueError):
            self.tasks.retry(old['id'], self.tasks.create)
        self.tasks.acknowledge([new['id']])
        self.assertEqual([t['id'] for t in self.state.values['taskInbox']], [new['id']])
        self.tasks.update(new['id'], 'done')
        self.tasks.start('demo', 'warning').warning('check')
        self.tasks.acknowledge([new['id']])
        self.assertEqual([t['status'] for t in self.state.values['taskInbox']], ['warning'])
        self.assertEqual(len(self.tasks.history()), 3)

    async def test_plugin_retry(self):
        from sakubot.plugin import Plugin
        plugin = Plugin(SimpleNamespace(system_tasks=self.tasks))
        async def retry(task):
            task.progress(80)
        plugin.system_task('demo', retry=retry).error('failed')
        item = self.state.values['taskInbox'][0]
        self.assertTrue(item['retryable'])
        self.tasks.retry(item['id'], None)
        await asyncio.gather(*plugin.jobs)
        self.assertEqual(self.state.values['taskInbox'][0]['status'], 'done')
