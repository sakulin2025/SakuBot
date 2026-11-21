import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock
from sakubot.store import Store
from sakubot.agents import Agents
from sakubot.calendar.service import CalendarService

class Repairs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name))
        self.runtime=NS(store=self.store,compression=NS(clear_agent=Mock()),registry=NS(loaded=lambda _:True),agent_jobs={})
    def tearDown(self):
        self.store.db.close();self.tmp.cleanup()
    async def test_fork_restrictions_snapshot_and_removal(self):
        a=Agents(self.runtime);self.runtime.agents=a
        self.runtime.main_history=lambda _:({'text':''},[{'role':'user','content':'original'}])
        source=a.get('main');source.tools_enabled=False;source.plugin_context_enabled=False
        fork=a.fork('main','console').instance
        self.assertFalse(fork.tools_enabled);self.assertFalse(fork.plugin_context_enabled)
        self.runtime.main_history=lambda _:({'text':''},[{'role':'user','content':'changed'}])
        self.assertEqual(fork.history[0]['content'],'original')
        a.declare('example','worker','Worker');other=a.fork('example:worker','console').instance
        a.remove('example')
        self.assertNotIn(other.id,a.declarations);self.assertFalse(other.active)
    async def test_fork_keeps_task_requirements(self):
        a=Agents(self.runtime);self.runtime.agents=a
        self.runtime.main_history=lambda _:({'text':''},[])
        self.runtime.config=NS(settings=NS(context_chars=48000))
        self.runtime.registry.plugins=[];self.runtime.registry.visible_plugin_ids=lambda _:set()
        self.runtime.main_target=lambda:'main'
        self.runtime.agent_slots=asyncio.Semaphore(1)
        def prepare_agent(inv):
            inv.metadata['_prompt_header'] = 'System'
            return {'prompt': 'System', 'name': 'Main', 'description': ''}
        self.runtime.prepare_agent = prepare_agent
        self.runtime.collect_wake_context=AsyncMock();self.runtime.recall_for_wake=AsyncMock()
        async def loop(messages,inv):
            contents=[row['content'] for row in inv.temporary_context]
            self.assertEqual(contents, ['【本轮任务要求】\nextra-context', '【本轮任务要求】\nrequired-task'])
            return 'done',{}
        self.runtime.agent_loop=loop
        fork=a.fork('main','console')
        result=await fork.wake('task',instructions='required-task',temporary_context='extra-context')
        self.assertEqual(result['result'],'done')
        self.assertNotIn(result['agent_id'],a.declarations)

    async def test_hidden_schedule_still_queryable(self):
        c=CalendarService(self.runtime);c.ensure_calendar('personal','Personal')
        c.save('schedule',{'start':'2026-11-18T09:00:00+08:00','end':'2026-11-18T10:00:00+08:00','visible':False},calendar_id='personal')
        rows=c.occurrences('2026-11-18','2026-11-18')
        self.assertEqual(len(rows),1);self.assertFalse(rows[0]['visible'])
if __name__=='__main__':unittest.main()
