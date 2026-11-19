import importlib.util
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,Mock
from types import SimpleNamespace as NS
spec=importlib.util.spec_from_file_location('life_under_test',Path(__file__).parents[1]/'extensions/virtual_life/life.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class State(dict):
    def set(self,key,value):self[key]=value
class Life(module.LifeCore):
    def __init__(self):
        self.id="virtual_life"
        self.state=State();self.config={};self.jobs=[]
        self.states=NS(update=Mock());self.condition_status=lambda:{'matched':True};self.calendars=NS(set_state=Mock());self.affect=NS(set_text=Mock())
        self.virtual_wake=AsyncMock(return_value={'run_id':'agent:test','result':'done'})
        self.emit=AsyncMock();self.publish_trigger=Mock()
        self.runtime=NS(store=NS(log=Mock()))
    def background(self,coro):
        import asyncio
        job=asyncio.create_task(coro);self.jobs.append(job);return job
class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_virtual_wake_and_persists_result(self):
        life=Life()
        self.assertTrue(await life._start_activity('rest','rest','autonomous'))
        self.assertFalse(await life._start_activity('rest','rest','autonomous'))
        await life._activity_job
        life.emit.assert_not_called();life.virtual_wake.assert_awaited_once()
        self.assertEqual(life.state['activities'][-1]['run_id'],'agent:test')
        self.assertEqual(life.state['activities'][-1]['result'],'done')
        self.assertIsNone(life.state.get('pending'))
    async def test_manual_bypasses_daily_limit_without_changing_schedule(self):
        life=Life();life.config={'daily_limit':1,'offpeak_required':False,'autonomous_enabled':False}
        life.state[life._today_key()]=99;life.state['next_activity_at']=123
        result=await life.start_activity(None,{'activity':'rest'})
        self.assertTrue(result['started']);self.assertFalse(result['counted'])
        duplicate=await life.start_activity(None,{'activity':'rest'})
        self.assertFalse(duplicate['started'])
        await life._activity_job
        self.assertEqual(life._today_count(),99);self.assertEqual(life.state['next_activity_at'],123)
        self.assertEqual(life.state['activities'][-1]['source'],'manual')
    async def test_manual_respects_peak_gate(self):
        life=Life();life.conditions_ok=lambda:False
        with self.assertRaises(ValueError):await life.start_activity(None,{'activity':'rest'})
        life.virtual_wake.assert_not_called()

    async def test_normal_mode_uses_main_queue(self):
        life=Life();life.config={'wake_mode':'normal','offpeak_required':False}
        result=await life.start_activity(None,{'activity':'rest'})
        self.assertTrue(result['started']);life.emit.assert_awaited_once()
        life.virtual_wake.assert_not_called()
        self.assertEqual(life.state['pending']['mode'],'normal')
        self.assertFalse(life.emit.call_args.kwargs['send_result_to_source'])
        self.assertEqual(life._today_count(),0)
    async def test_mode_switch_does_not_change_running_activity(self):
        life=Life();life.config={'wake_mode':'normal'}
        await life._start_activity('rest','rest','manual')
        life.config['wake_mode']='virtual'
        self.assertFalse(await life._start_activity('rest','rest','manual'))
        self.assertEqual(life.state['pending']['mode'],'normal')
    async def test_normal_enqueue_failure_cleans_pending(self):
        life=Life();life.config={'wake_mode':'normal'};life.emit.side_effect=ValueError('enqueue failed')
        with self.assertRaises(ValueError):await life._start_activity('rest','rest','manual')
        self.assertIsNone(life.state.get('pending'))

    async def test_feeling_is_prepared_before_normal_wake(self):
        life = Life()
        life.config = {'wake_mode': 'normal'}
        draft = {'id': 'draft', 'text': '雨后有一点松快'}
        life.state['feeling_draft'] = draft
        life.prepare_feeling = AsyncMock(return_value={'feeling': '松了一口气'})

        async def submit(*args, **kwargs):
            self.assertEqual(life.state['pending']['feeling'], {'feeling': '松了一口气'})
            self.assertEqual(life.state['pending']['feeling_draft_id'], draft['id'])

        life.emit.side_effect = submit
        self.assertTrue(await life._start_activity('rest', '休息', 'manual'))
        life.prepare_feeling.assert_awaited_once_with(draft, goal='休息', label='休息')
        self.assertEqual(life.state['feeling_draft'], draft)

    async def test_failed_feeling_preparation_keeps_draft(self):
        life = Life()
        life.config = {'wake_mode': 'normal'}
        draft = {'id': 'draft', 'text': '暂存'}
        life.state['feeling_draft'] = draft
        life.prepare_feeling = AsyncMock(side_effect=ValueError('模型未就绪'))
        self.assertTrue(await life._start_activity('rest', '休息', 'manual'))
        self.assertEqual(life.state['feeling_draft'], draft)
        self.assertEqual(life.state['feeling_error'], '模型未就绪')
        self.assertNotIn('feeling', life.state['pending'])
        self.assertEqual(life.state['pending']['feeling_text'], draft['text'])

    async def test_failure_finishes_activity(self):
        life=Life();life.virtual_wake.side_effect=ValueError('failed')
        await life._start_activity('rest','rest','schedule');await life._activity_job
        self.assertEqual(life.state['activities'][-1]['outcome'],'failed')
        self.assertIsNone(life.state.get('pending'))
    async def test_orphan_on_restart_is_cancelled(self):
        life=Life();life.state['pending']={'mode':'virtual','uid':'old','kind':'rest','source':'autonomous'}
        life._resolve_pending()
        self.assertEqual(life.state['activities'][-1]['outcome'],'cancelled')

class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_preserves_details_and_filters_forks(self):
        from extensions.virtual_life import Extension
        own={'id':'fork:one','ephemeral':True,'plugin_id':'virtual_life'}
        fake=NS(id='virtual_life',status=lambda:{'activity':'idle'},_activity_job=None,condition_status=lambda:{'matched':True,'items':[]},
            state={'activities':[{'result':'full result','error':'error detail'}]},config={},
            interests=lambda:[],knowledge=lambda:[],
            affect=NS(read=lambda:[{'dimension':'vl_mood','value':70},{'dimension':'other','value':1}]),
            runtime=NS(states=NS(list=lambda:[]),agents=NS(list=lambda:[own,{'id':'fork:other','ephemeral':True,'plugin_id':'other'}])),
            diary=lambda limit:{'items':[{'id':'diary:one','title':'Diary'}]})
        result=await Extension.dashboard(fake,None)
        self.assertEqual(result['activities'][0]['result'],'full result')
        self.assertEqual(len(result['dimensions']),1)
        self.assertEqual(result['forks'],[own])
        self.assertEqual(result['config']['daily_limit'],6)

class InnerTests(unittest.IsolatedAsyncioTestCase):
    def make_life(self):
        from extensions.virtual_life.inner import InnerLife

        life = InnerLife()
        life.id = 'virtual_life'
        life.config = {}
        life.state = State()
        life.affect = NS(read=lambda: [{'dimension': 'vl_mood', 'title': '心情', 'value': 66}], update=Mock())
        life.runtime = NS(
            config=NS(settings=NS(enabled=True)),
            agents=NS(declarations={'fork:life': {'ephemeral': True, 'plugin_id': 'virtual_life', 'source': 'main'}},
                      profile=lambda _: {'ready': True, 'busy': False, 'effective_persona_id': 'main'},
                      is_main=lambda identifier: identifier in ('main', 'fork:life')),
            personas=NS(get=lambda _: {'name': '主角色', 'prompt': '保持好奇，直率表达。'}),
            conversation=NS(respond=AsyncMock(return_value='response')),
        )
        return life

    async def test_inner_uses_reflection_once_and_guides_later_wakes(self):
        life = self.make_life()
        model = AsyncMock(return_value={
            'result': '语言：明快\n节奏：简短\n行事与创作：先试反例\n现在要做：研究月面轮廓\n第一步：比较两幅观测图\n缘由：先前有新发现', 'run_id': 'inner:run',
        })
        life.get_agent = lambda _: NS(wake=model)
        life.remember_reflection({'thought': '好奇', 'diary_id': '', 'mood': 66, 'energy': 55},
                                 [{'name': '兴奋', 'intensity': 75, 'reason': '有新发现'}],
                                 {'sharing': 70}, '读到了一个反例', {'uid': 'activity'})
        await life.refresh_inner()
        await life.refresh_inner()
        model.assert_awaited_once()
        self.assertFalse(model.call_args.kwargs['persist'])
        self.assertEqual(life.state['style_guidance']['experience']['activity_id'], 'activity')
        inv = NS(agent_id='main', metadata={}, inject_context=Mock())
        life.wake_context(inv)
        self.assertIn('先试反例', inv.inject_context.call_args.args[0])
        self.assertEqual(life.wake_context(NS(agent_id='virtual_life:inner')), '')

    async def test_sharing_is_advice_even_without_inner_guidance(self):
        life = self.make_life()
        life.config['inner_enabled'] = False
        invocation = NS(agent_id='main', inject_context=Mock())
        reminder = life.wake_context(invocation)
        self.assertIn('分享欲', reminder)
        self.assertIn('已有的沟通上下文', reminder)
        self.assertNotIn('网页', reminder)
        invocation.inject_context.assert_not_called()
        life.runtime.conversation.respond.assert_not_called()

    async def test_one_shot_feeling_is_not_applied_to_a_chat_or_style_history(self):
        life = self.make_life()
        model = AsyncMock(return_value={
            'result': '语言：轻松\n节奏：缓慢\n行事与创作：给感受留一点空间\n**现在要做：** 写一段雨后速记\n**第一步**：从雨后的气味写起\n缘由：雨后的情境\n此刻感受：松了一口气',
            'run_id': 'inner:one-shot',
        })
        life.get_agent = lambda _: NS(wake=model)
        draft = {'id': 'draft', 'text': '想象雨后的空气'}
        life.state['feeling_draft'] = draft
        feeling = await life.prepare_feeling(draft, goal='自由活动', label='自由活动')
        self.assertIn('【一次性感受植入】', model.call_args.args[0])
        self.assertIn(draft['text'], model.call_args.args[0])
        self.assertIn('保持好奇，直率表达。', model.call_args.args[0])
        self.assertIn('- 心情：66', model.call_args.args[0])
        self.assertNotIn('temporary_context', model.call_args.kwargs)
        self.assertFalse(model.call_args.kwargs['persist'])
        life.state['pending'] = {'uid': 'activity', 'mode': 'virtual', 'feeling': feeling,
                                 'feeling_draft_id': draft['id'], 'feeling_text': draft['text']}
        ordinary = NS(agent_id='main', metadata={}, inject_context=Mock())
        life.wake_context(ordinary)
        ordinary.inject_context.assert_not_called()
        self.assertEqual(life.state['feeling_draft'], draft)

        activity = NS(agent_id='fork:life', metadata={'data': {'life_activity': 'activity'}},
                      inject_context=Mock())
        life.wake_context(activity)
        request = activity.inject_context.call_args_list[-1]
        self.assertIn('- 此刻感受：松了一口气', request.args[0])
        self.assertEqual(request.kwargs['role'], 'user')
        self.assertEqual(life.state['feeling_draft'], draft)
        self.assertTrue(life.state['pending']['feeling_received'])
        self.assertNotIn('style_guidance', life.state)
        self.assertNotIn('last_experience', life.state)

    async def test_discovery_keeps_source_and_can_resume_interest(self):
        life = self.make_life()
        interest = await life.interests_tool(None, {'action': 'save', 'name': '地球光', 'question': '为什么月面还有轮廓？'})
        args = {'action': 'save', 'title': '反照', 'finding': '来自地球的反射光',
                'changed_view': '天空不是全暗', 'sources': ['https://example.org/article'], 'interest_id': interest['id']}
        first = await life.knowledge_tool(None, args)
        self.assertEqual(first, await life.knowledge_tool(None, args))
        self.assertEqual(len(life.knowledge()), 1)
        self.assertIn('- 兴趣 ID：' + interest['id'], life.exploration_context())
