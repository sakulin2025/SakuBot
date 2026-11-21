import asyncio
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from extensions.virtual_life import DEFAULTS, Extension
from extensions.virtual_life.life import REFLECTION_GOAL, LifeCore
from extensions.virtual_life.plans import LifePlans
from extensions.virtual_life.routine import ZONE


class State(dict):
    def get(self, key, default=None):
        return deepcopy(super().get(key, default))

    def set(self, key, value):
        self[key] = deepcopy(value)


class Life(LifeCore, LifePlans):
    def __init__(self, now):
        self.id = 'virtual_life'
        self.state = State()
        self.config = {**DEFAULTS, 'interval_min_minutes': 60, 'interval_max_minutes': 60}
        self.state.set('routine', {
            'day': now.date().isoformat(), 'energy': 100,
            'energy_recovery_since': now.timestamp(),
            'loneliness': {'value': 10, 'at': now.timestamp()},
            'mood': {'name': '平静', 'intensity': 68}, 'next_mood': None, 'contacts': [],
            'reflection_day': '', 'last_reflection': 0, 'next_activity_at': now.timestamp() + 3600,
        })
        self._activity_job = None
        self.states = SimpleNamespace(read=lambda _: {'status': 'unknown'}, update=Mock())
        self.runtime = SimpleNamespace(
            sources_started=True, store=SimpleNamespace(log=Mock()),
            states=SimpleNamespace(conditions=Mock(return_value={'matched': True})),
            agents=SimpleNamespace(profile=Mock(return_value={'ready': True}), is_main=lambda agent: agent == 'main'),
            config=SimpleNamespace(settings=SimpleNamespace(enabled=True)),
        )
        self.virtual_wake = AsyncMock(return_value={'run_id': 'agent:test', 'result': 'done'})
        self.emit = AsyncMock()
        self.event_status = Mock(return_value={'status': 'pending'})
        self.publish_trigger = Mock()

    def background(self, coroutine):
        return asyncio.create_task(coroutine)

    def main_invocation(self):
        pending = self.state.get('pending')
        return SimpleNamespace(agent_id='main', metadata={'wake_events': [{'uid': pending['uid'], 'source': self.id}]})


class WakeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 22, 10, tzinfo=ZONE)
        self.enterContext(patch('extensions.virtual_life.life.datetime', wraps=datetime)).now.side_effect = lambda _: self.now
        self.enterContext(patch('extensions.virtual_life.life.time', SimpleNamespace(time=lambda: self.now.timestamp())))
        self.life = Life(self.now)

    async def test_virtual_wake_declines_overlap_and_finishes(self):
        self.assertTrue(await self.life.dispatch(self.now, 'free', 'autonomous', goal='自己选题'))
        self.assertFalse(await self.life.dispatch(self.now, 'free', 'manual'))
        await self.life._activity_job
        self.life.emit.assert_not_awaited()
        self.life.virtual_wake.assert_awaited_once()
        self.assertEqual(self.life.virtual_wake.call_args.args, ('自己选题',))
        self.assertEqual(self.life.state['activities'][-1]['outcome'], 'done')
        self.assertIsNone(self.life.state.get('pending'))

    async def test_manual_wake_bypasses_daily_limit(self):
        self.life.config.update(daily_limit=1, autonomous_enabled=False)
        key = 'day:' + self.now.date().isoformat()
        self.life.state.set(key, 99)
        self.assertEqual(await self.life.start_activity(None, {'goal': '读书'}),
                         {'started': True, 'counted': False, 'reason': ''})
        await self.life._activity_job
        self.assertEqual(self.life.state.get(key), 99)
        self.assertEqual(self.life.state['activities'][-1]['source'], 'manual')

    async def test_manual_wake_respects_sleep_and_state_conditions(self):
        self.life.runtime.states.conditions.return_value = {'matched': False}
        self.assertEqual((await self.life.start_activity(None, {}))['reason'], '当前状态条件不满足')
        self.life.runtime.states.conditions.return_value = {'matched': True}
        self.now = self.now.replace(hour=23, minute=45)
        self.assertEqual((await self.life.start_activity(None, {}))['reason'], '当前是睡眠时间')
        self.life.virtual_wake.assert_not_awaited()
        self.life.emit.assert_not_awaited()
        owner = SimpleNamespace(metadata={'wake_events': [{'id': 1}], '_life_owner_wake_id': 1})
        background = SimpleNamespace(metadata={'wake_events': [{'id': 2}], '_life_owner_wake_id': 1})
        self.assertIn('睡眠时间', self.life.affect_context(owner))
        self.assertEqual(self.life.affect_context(background), '')

    async def test_normal_wake_uses_plan_as_body_and_consumes_it_on_receipt(self):
        self.life.config['wake_mode'] = 'normal'
        plan = self.life.update_plans({'action': 'save', 'title': '找资料', 'guidance': '查查地球光。'})['plan']
        self.assertTrue((await self.life.start_activity(None, {}))['started'])
        self.life.virtual_wake.assert_not_awaited()
        self.life.emit.assert_awaited_once()
        self.assertEqual(self.life.emit.call_args.args, ('wake', plan['guidance']))
        self.assertFalse(self.life.emit.call_args.kwargs['send_result_to_source'])
        self.assertIsNone(self.life.plans()[0]['consumed_at'])
        self.life.wake_context(self.life.main_invocation())
        self.assertIsNotNone(self.life.plans()[0]['consumed_at'])

    async def test_normal_enqueue_failure_cleans_pending(self):
        self.life.config['wake_mode'] = 'normal'
        self.life.emit.side_effect = ValueError('enqueue failed')
        with self.assertRaises(ValueError):
            await self.life.start_activity(None, {})
        self.assertIsNone(self.life.state.get('pending'))
        self.assertEqual(self.life.state['activities'][-1]['outcome'], 'failed')

    async def test_virtual_failure_and_orphan_finish(self):
        self.life.virtual_wake.side_effect = ValueError('failed')
        self.assertTrue(await self.life.dispatch(self.now, 'free', 'autonomous'))
        orphan = self.life.state.get('pending')
        await self.life._activity_job
        self.assertEqual(self.life.state['activities'][-1]['outcome'], 'failed')
        self.life.state.set('pending', orphan)
        self.life.resolve_pending()
        self.assertIsNone(self.life.state.get('pending'))
        self.assertEqual(self.life.state['activities'][-1]['outcome'], 'cancelled')

    async def test_reflection_sets_emotion_once_for_next_awake_day(self):
        self.life.config['wake_mode'] = 'normal'
        self.now = self.now.replace(hour=23)
        await self.life.tick()
        self.assertEqual(self.life.emit.call_args.args, ('wake', REFLECTION_GOAL))
        invocation = self.life.main_invocation()
        args = {'mood': '期待', 'intensity': 76}
        with self.assertRaises(ValueError):
            await self.life.reflect(SimpleNamespace(agent_id='main', metadata={}), args)
        await self.life.reflect(invocation, args)
        with self.assertRaises(ValueError):
            await self.life.reflect(invocation, args)
        self.life.event_status.return_value = {'status': 'done'}
        await self.life.tick()
        self.life.emit.assert_awaited_once()
        self.assertEqual(self.life.state.get('routine')['mood']['name'], '平静')
        self.now = (self.now + timedelta(days=1)).replace(hour=8)
        self.life.sync_routine(self.now)
        self.assertEqual(self.life.state.get('routine')['mood'], {'name': '期待', 'intensity': 76})
        self.assertIsNone(self.life.state.get('routine')['next_mood'])
        self.assertEqual(self.life.energy(self.now), 100)

    async def test_activity_consumes_energy_and_idle_recovers(self):
        await self.life.dispatch(self.now, 'free', 'manual')
        await self.life._activity_job
        self.assertEqual(self.life.energy(self.now), 90)
        self.now += timedelta(hours=1)
        self.assertEqual(self.life.energy(self.now), 94)

    async def test_dashboard_uses_current_activity_and_plan_projections(self):
        activities = [{'outcome': 'done', 'kind': 'free'}, {'outcome': 'failed', 'kind': 'reflection'}]
        self.life.state.set('activities', activities)
        self.life.status = lambda: {'pending': False, 'energy': 90}
        self.life.runtime.states.list = lambda: [{'id': 'test.state'}]
        result = await Extension.dashboard(self.life, None)
        self.assertEqual(result['activities'], list(reversed(activities)))
        self.assertEqual(result['plans'], [])
        self.assertEqual(result['state_catalog'], [{'id': 'test.state'}])
