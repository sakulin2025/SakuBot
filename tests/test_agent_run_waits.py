import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from sakubot.agent_instance import AgentInstance
from sakubot.store import Store
from sakubot.tool_access import ToolAccess


class AgentRunWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name))
        self.addCleanup(store.db.close)

        def prepare(inv):
            inv.metadata['_prompt_header'] = 'Contract'
            return {'name': 'Agent'}

        self.runtime = NS(store=store, registry=NS(loaded=lambda _: True),
                          agent_jobs={}, agent_slots=asyncio.Semaphore(1),
                          main_target=lambda: 'main', prepare_agent=prepare,
                          collect_wake_context=AsyncMock(), recall_for_wake=AsyncMock())
        self.runtime.tool_access = ToolAccess(self.runtime)
        instance = AgentInstance(NS(runtime=self.runtime), 'plugin:worker')
        self.agent = instance.bind('plugin')
        self.agent_loop_entered = []

        async def loop(messages, invocation):
            goal = invocation.metadata['wake_goal']
            self.agent_loop_entered.append(goal)
            return goal, []

        self.runtime.agent_loop = loop

    async def test_tool_cannot_await_another_wake_of_its_own_agent(self):
        wake = []
        prior_loop = self.runtime.agent_loop

        async def loop(messages, invocation):
            if invocation.metadata['wake_goal'] == 'first':
                wake.append(self.agent.wake('follow-up'))
                with self.assertRaisesRegex(ValueError, '不能在自己的运行中等待'):
                    await wake[0]
            return await prior_loop(messages, invocation)

        self.runtime.agent_loop = loop
        result = await asyncio.wait_for(self.agent.wake('first'), 1)
        follow_up = await asyncio.wait_for(wake[0], 1)
        self.assertEqual([result['result'], follow_up['result']], ['first', 'follow-up'])

    async def test_started_callback_guard_preserves_unawaited_scheduling(self):
        scheduled = []
        rejections = []

        async def started(event):
            if event['invocation'].metadata['wake_goal'] == 'first':
                scheduled.append(self.agent.wake('follow-up'))
                try:
                    await scheduled[0]
                except ValueError as exc:
                    rejections.append(str(exc))

        self.agent.on('started', started)
        await asyncio.wait_for(self.agent.wake('first'), 1)
        await asyncio.wait_for(scheduled[0], 1)
        self.assertEqual(len(rejections), 1)
        self.assertEqual(self.agent_loop_entered, ['first', 'follow-up'])

    async def test_started_callback_has_a_deadline_for_indirect_waits(self):
        async def started(event):
            if event['invocation'].metadata['wake_goal'] == 'first':
                await asyncio.gather(self.agent.wake('would deadlock'))

        self.agent.on('started', started)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.agent.wake('first', timeout=0.03), 1)
        result = await asyncio.wait_for(self.agent.wake('recovered'), 1)
        self.assertEqual(result['result'], 'recovered')
        self.assertEqual(self.agent_loop_entered, ['recovered'])
