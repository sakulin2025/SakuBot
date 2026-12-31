import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sakubot.config import Config, Settings
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store


class WakeSchedulerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        self.enterContext(patch.object(Settings, 'ready', return_value=True))
        self.runtime = Runtime(Config(), Store(root))
        self.store = self.runtime.store
        self.addCleanup(self.store.db.close)
        self.runtime.registry.loaded = Mock(return_value=True)
        self.runtime.registry.runtime = self.runtime
        self.control = self.runtime.control
        self.settings = self.runtime.config.settings.conversation
        self.settings.wake_insertion = 'same_source_boundary'
        self.settings.same_source_priority = True

    def pending(self):
        return self.store.rows("SELECT * FROM events WHERE kind='wake' AND status='pending' ORDER BY id")

    def operation(self, run, action, index, status='done', send=False):
        tasks = self.control.operations
        op = tasks.create(action, {'id':f'plugin_{index}'}, run, 'system_control',
                          {'notify':True, 'send_result_to_source':send})
        if status != 'queued':
            tasks.update(op['id'], status)
        return op['id']

    async def test_sixteen_operations_one_wake_and_idempotent_recovery(self):
        ids = [self.operation('origin', action, i) for action in ('plugin.dev_enable','plugin.dev_bind')
               for i in range(8)]
        await self.control.notify_completed()
        self.assertEqual(len(self.pending()), 1)
        event, = self.pending()
        data = json.loads(event['meta'])
        self.assertEqual([item['id'] for item in data['management_operations']], ids)
        self.assertFalse(data['send_result_to_source'])
        self.assertIn('16', event['text'])
        self.assertNotIn('plugin_0', event['text'])
        self.store.execute("UPDATE system_operations SET context=json_set(context,'$.notify',json('true'))")
        await self.control.notify_completed()
        self.assertEqual(len(self.pending()), 1)

    async def test_wait_for_terminal_siblings_without_blocking_other_runs(self):
        for i in range(23):
            self.operation('batch', 'plugin.reload', i)
        last = self.operation('batch','plugin.reload',24,'queued')
        other = self.operation('other','plugin.reload',0)
        await self.control.notify_completed()
        self.assertEqual([json.loads(e['meta'])['management_operation'] for e in self.pending()], [other])
        self.control.operations.update(last,'failed',error='private details')
        self.operation('batch','plugin.reload',25,'interrupted',send=True)
        await self.control.notify_completed()
        self.assertEqual(len(self.pending()),3)
        summary = self.pending()[1]
        self.assertIn('失败 1',summary['text'])
        self.assertNotIn('private details',summary['meta'])
        self.assertEqual(len(json.loads(summary['meta'])['management_operations']),24)

    async def wake(self, source='demo', **kwargs):
        return await self.runtime.emit('wake', source, 'example', **kwargs)

    def start(self):
        event = self.store.claim()
        self.runtime.current_run = {'id':'run','event_id':event['id']}
        return Invocation('run','main',metadata={'wake_events':[event], '_main_event_id':event['id']})

    async def test_same_source_before_start_and_during_run(self):
        for _ in range(16):
            await self.wake(insertion='same_source_boundary')
        inv = self.start()
        messages = []
        self.assertEqual(self.runtime.absorb_wakes(messages,inv,startup=True),15)
        self.assertEqual(len(inv.metadata['wake_events']),16)
        self.assertEqual(len(set(inv.metadata['absorbed_events'])),15)
        await self.wake('different',insertion='same_source_boundary')
        await self.wake(insertion='same_source_boundary')
        self.assertEqual(self.runtime.absorb_wakes(messages,inv),1)
        self.assertEqual(self.runtime.absorb_wakes(messages,inv),0)
        self.assertEqual([r['source'] for r in self.pending()],['different'])

    async def test_correlated_queue_and_boundary(self):
        async def result(group, timing='queue', **options):
            await self.wake(merge='correlated', group=group, insertion=timing, **options)
        await result('a')
        await result('b')
        await result('a')
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv,startup=True),1)
        await result('a')
        await result('a','boundary',send_result_to_source=False)
        await result('a','boundary')
        self.assertEqual(self.runtime.absorb_wakes([],inv),1)
        self.assertEqual(len(self.pending()),3)
        inv.metadata['_remaining_tool_rounds'] = 0
        await result('a','boundary')
        self.assertEqual(self.runtime.absorb_wakes([],inv),0)

    async def test_protected_wakes_and_independent_deliveries(self):
        await self.wake(insertion='same_source_boundary',meta={'endpoint_channel':'a'})
        for extra in ({'endpoint_channel':'b'}, {'temporary_wake':True}, {'reply_target':'fixed'},
                      {'retry_from_run':'previous'}, {'startup_wake':True}):
            await self.wake(insertion='same_source_boundary',meta={'endpoint_channel':'a', **extra})
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv,startup=True),0)
        self.assertEqual(len(self.pending()),5)

    async def test_default_queue_is_independent_and_explicit_queue_merges_only_on_start(self):
        await self.wake(merge='same_source')
        await self.wake(merge='same_source')
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv,startup=True),1)
        await self.wake(merge='same_source')
        self.assertEqual(self.runtime.absorb_wakes([],inv),0)
        with self.assertRaises(ValueError):
            await self.wake(merge='correlated')

    async def test_worker_submits_one_model_request_for_sixteen_wakes(self):
        import httpx
        from unittest.mock import AsyncMock
        from sakubot.model import Model
        runtime = self.runtime
        runtime.config.settings = Settings(
            compression_enabled=False, main_model_id='model',
            providers=[{'id':'test','name':'Test','api_base':'https://example.test'}],
            models=[{'id':'model','provider_id':'test','model_id':'mock'}],
            conversation={'wake_insertion':'same_source_boundary','same_source_priority':True})
        runtime.model = Model(runtime.config.settings)
        await runtime.model.close()
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'message':{'role':'assistant','content':'ok'}}]})

        runtime.model.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(runtime.model.close)
        runtime.deliver_reply = AsyncMock()
        runtime.recall_for_wake = AsyncMock()
        runtime.registry.model_tools = Mock(return_value=[])
        finished = asyncio.Event()
        runtime.agents.get('main').bind('test').on('finished',lambda event:finished.set())
        for i in range(16):
            await runtime.emit('wake','demo',f'item-{i:02d}',insertion='same_source_boundary')
        worker = asyncio.create_task(runtime.worker())
        try:
            await asyncio.wait_for(finished.wait(),3)
        finally:
            worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)
        rows = self.store.rows("SELECT status,error FROM runs")
        self.assertEqual(rows,[{'status':'done','error':''}])
        self.assertEqual(len(requests),1)
        runtime.recall_for_wake.assert_awaited_once()
        content = str(requests[0]['messages'])
        for i in range(16):
            self.assertEqual(content.count(f'item-{i:02d}'),1)
        ids = self.store.rows("""SELECT DISTINCT json_extract(meta,'$.wake_request_id') AS request
            FROM events WHERE kind='wake' AND status='done'""")
        self.assertEqual(len(ids),1)
        self.assertTrue(ids[0]['request'])
        self.assertEqual(len(self.store.rows("SELECT id FROM events WHERE kind='wake' AND status='done'")),16)

    async def test_old_run_token_and_restart_before_submission(self):
        self.store.event('wake','demo','old',target='main',
                         meta={'insertion_mode':'same_source_boundary','insertion_run_id':'past'})
        self.store.event('wake','demo','new',target='main',
                         meta={'insertion_mode':'same_source_boundary','insertion_run_id':'past'})
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv,startup=True),1)
        self.store.execute("UPDATE events SET meta=json_set(meta,'$.wake_submitted',json('true')) WHERE id=?",
                           (inv.metadata['_main_event_id'],))
        reopened = Store(self.runtime.config.root)
        self.addCleanup(reopened.db.close)
        self.assertEqual([r['status'] for r in reopened.rows("SELECT status FROM events ORDER BY id")],
                         ['interrupted','pending'])
        self.assertNotIn('absorbed_run_id',json.loads(self.pending()[0]['meta']))

    async def test_queue_does_not_join_after_start_and_independent_events_never_join(self):
        await self.wake(merge='same_source')
        inv = self.start()
        await self.wake(merge='same_source')
        await self.wake(merge='isolated')
        self.assertEqual(self.runtime.absorb_wakes([],inv),0)
        other = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],other,startup=True),0)
        self.assertEqual(len(self.pending()),1)

    async def test_same_source_priority_and_any(self):
        self.settings.same_source_priority = False
        await self.wake('one',insertion='same_source_boundary')
        await self.wake('two',insertion='same_source_boundary')
        await self.wake('one',insertion='same_source_boundary')
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv,startup=True),0)
        self.settings.same_source_priority = True
        self.assertEqual(self.runtime.absorb_wakes([],inv),1)
        await self.wake('one',insertion='next_boundary')
        await self.wake('two',insertion='next_boundary')
        self.start()
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([],inv),1)

    async def test_cross_source_batch_stops_at_next_source(self):
        for source in ('one', 'two', 'two', 'one'):
            await self.wake(source, insertion='next_boundary')
        inv = self.start()
        self.assertEqual(self.runtime.absorb_wakes([], inv), 2)
        self.assertEqual(len(self.pending()), 1)
