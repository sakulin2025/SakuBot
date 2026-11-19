import json
import time
import uuid
from datetime import datetime
from pathlib import Path

from sakubot.plugin import Plugin, object_schema, text
from sakubot.plugin_support import field, collection, settings_section
from .life import LifeCore, ACTIVITY_VALUES, KIND_LABELS, ZONE
from .inner import InnerLife, DRIVE_FIELDS, short
from .emotion_runtime import LifeEmotions
from .identity import LifeIdentity

DEFAULTS = {'wake_mode':'virtual','autonomous_enabled': True, 'interval_minutes': 90, 'jitter_minutes': 30, 'daily_limit': 6,
            'active_start': '08:00', 'active_end': '23:00', 'life_sketch': '',
            'inner_enabled': True}
OUTCOME_LABELS = {'reflected': '已反思', 'unreflected': '未反思', 'cancelled': '已取消', 'failed': '失败'}
SOURCE_LABELS = {'autonomous': '自主', 'schedule': '日程', 'manual': '手动'}


class Extension(LifeCore, InnerLife, LifeEmotions, LifeIdentity, Plugin):
    name = 'virtual_life'

    def setup(self):
        self.config = self.configure(DEFAULTS)
        if 'state_conditions' not in self.config:
            self.config.update(state_conditions=[{'state_id':'deepseek_balance.pricing_period','operator':'eq','value':'off_peak'}] if self.config.get('offpeak_required',True) else [],condition_mode='all',unknown_state_policy='allow' if self.config.get('missing_state_policy')=='allow' else 'block',trigger_on_match=False)
            self.config.pop('offpeak_required',None);self.config.pop('missing_state_policy',None);self.config.save()
        obsolete_share_fields = {'share_enabled', 'share_daily_limit', 'share_cooldown_minutes'}
        if obsolete_share_fields.intersection(self.config):
            for key in obsolete_share_fields:
                self.config.pop(key, None)
            self.config.save()
        self.api('conditions',self.save_conditions,methods=('POST',))
        self.api('dashboard', self.dashboard)
        self.api('start', self.start_api,methods=('POST',))
        self.api('feeling', self.save_feeling, methods=('POST',))
        self.tool('virtual_life_start','立即开始一次虚拟人生主动活动，按配置使用普通唤醒或虚拟唤醒。须先完成性格、兴趣和目标的初始化。手动触发不增加当日次数、不受每日上限、自动活动开关、活跃时段或间隔限制；仍遵循通用状态条件，已有活动运行时不会重复启动。返回started、reason、activity、counted=false。',object_schema({'activity':{'type':'string','enum':['auto','free','explore','create','review','rest'],'description':'默认auto，自由探索或在精力低时休息；也可指定探索、创作、回顾、休息'},'goal':text('可选活动目标，最多4000字符；留空使用该类活动默认目标')}),self.start_activity,audience='main')
        self.api('diary/{identifier}', self.diary_detail)
        self.fields = json.loads((Path(__file__).parent / 'plugin.json').read_text())['settings']['fields']
        self.setup_emotions()
        self.setup_identity()
        self.affect.declare('vl_curiosity', '好奇', description='探索欲，影响自主活动选择')
        self.affect.declare('vl_intimacy', '亲密', description='与用户的亲近感')
        self.affect.declare_text('vl_thought', '此刻想法', description='最近一次反思留下的想法')
        self.affect.declare_text('vl_doing', '正在做', description='当前生活活动，由插件自动置位')
        self.calendars.ensure_calendar('virtual_life', '虚拟人生')
        self.states.declare('activity','虚拟人生活动',type='string',values=ACTIVITY_VALUES,access='readonly')
        self.states.update('activity','idle')
        for key, label in DRIVE_FIELDS.items():
            if key != 'loneliness':
                self.affect.declare('vl_' + key, label, description='生活反思记录的表达动机')
        self.setup_inner()
        self.tool('virtual_life_reflect',
                  '提交一次结构化生活反思，插件据此写入你的内在状态（心情/精力/好奇/亲密/此刻想法）并可存日记。精力按活动时长自动计算。'
                  '自主生活活动结束前必须调用；平时有强烈感受时也可调用。不要改用 affect_report 管理这些数值。',
                  object_schema({
                      'mood': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '此刻心情，0最低落，100最愉悦'},
                      'energy': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '兼容旧调用的主观精力值，可省略。实际精力由活动时长计算'},
                      'curiosity': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '可选，好奇程度'},
                      'intimacy': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '可选，与用户的亲近感'},
                      'mood_note': text('可选，心情备注，最多200字符'),
                      'experience': text('本轮具体发生了什么、发现或做出了什么，最多800字'),
                      'emotions': {'type': 'array', 'maxItems': 4, 'description': '可同时存在的具体情绪，不必归成单一好坏分', 'items': object_schema({
                          'name': text('情绪名，例如兴奋、疲倦、失落或平静'),
                          'intensity': {'type': 'integer', 'minimum': 0, 'maximum': 100},
                          'reason': text('这种情绪的具体缘由'),
                      }, required=('name', 'intensity'))},
                      **{key: {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': label}
                         for key, label in DRIVE_FIELDS.items()},
                      'thought': text('此刻想法，1至500字符，会作为内在状态被动呈现给你之后的每次醒来'),
                      'diary': text('可选，日记正文，最多20000字符，存入虚拟人生日历'),
                      'diary_title': text('可选，日记标题'),
                  }, required=('mood', 'thought')),
                  self.reflect, audience='main')
        self.tool('virtual_life_status', '查看自己的虚拟生活状态：当前活动、内在状态各维度、节律门控、今日活动数与下次活动时间。',
                  object_schema(), self._status, audience='main')
        self.tool('virtual_life_diary', '翻阅自己的日记。action=list 返回最近日记摘要，read 按 id 读全文。',
                  object_schema({
                      'action': {'type': 'string', 'enum': ['list', 'read'], 'description': '默认list'},
                      'id': text('read 时的日记ID，来自 list 结果'),
                      'query': text('可选，按标题或正文过滤'),
                      'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'description': 'list 条数，默认20'},
                  }), self._diary, audience='main')
        self.trigger_source('activity.completed', '生活活动完成', event_schema=object_schema({
            'kind': text('活动类型：free/explore/create/review/rest/schedule'),
            'source': text('autonomous/schedule'),
            'outcome': text('reflected/unreflected/cancelled/failed'),
            'mood': {'type': 'integer', 'description': '反思提交时的心情，未反思时缺省'},
            'at': {'type': 'number', 'description': 'Unix秒'}}))
        self.trigger_source('diary.written', '日记写就', event_schema=object_schema({
            'diary_id': text('日记记录ID'), 'title': text('标题'), 'at': {'type': 'number', 'description': 'Unix秒'}}))
        self.trigger_source('mood.notable', '心情显著变化', event_schema=object_schema({
            'previous': {'type': 'integer', 'description': '变化前心情'},
            'value': {'type': 'integer', 'description': '变化后心情'},
            'at': {'type': 'number', 'description': 'Unix秒'}}))
        self.management('虚拟人生', [
            collection('activities', '活动记录', [field('at', '时间'), field('kind', '类型'), field('source', '来源'),
                                                field('outcome', '结果'), field('mood', '心情'), field('energy', '精力'),
                                                field('thought', '想法')], create=False, edit=False, remove=False),
            collection('diary', '日记', [field('id', 'ID'), field('title', '标题'), field('at', '时间'),
                                         field('preview', '摘要')], create=False, edit=False, remove=True),
            settings_section(self.fields, label='生活节律设置'),
        ], self.view, self.manage, icon='persona', group_id='productivity')

    async def start(self):
        self._activity_job=None
        if self.state.get('next_activity_at') is None:
            self.state.set('next_activity_at', time.time() + 300)
        self.background(self.life_loop())
        self.background(self.inner_loop())
        self.background(self.emotion_loop())

    async def save_conditions(self,request):
        data=await request.json()
        if not isinstance(data,dict) or set(data)!={'state_conditions','condition_mode','unknown_state_policy','trigger_on_match'}:raise ValueError('条件配置无效')
        if not isinstance(data['state_conditions'],list) or len(data['state_conditions'])>50 or type(data['trigger_on_match']) is not bool:raise ValueError('条件配置无效')
        self.runtime.states.conditions(data['state_conditions'],data['condition_mode'],data['unknown_state_policy'])
        self.config.update(data);self.config.save()
        self.state.set('conditions_last_match',self.condition_status()['matched'])
        return {'saved':True}

    async def save_feeling(self, request):
        data = await request.json()
        if not isinstance(data, dict) or set(data) != {'text'}:
            raise ValueError('感受植入参数无效')
        text = short(data['text'], 2000, '一次性感受')
        draft = {'id': uuid.uuid4().hex, 'text': text} if text else None
        self.state.set('feeling_draft', draft)
        self.state.set('feeling_error', '')
        return {'feeling_draft': draft, 'feeling_error': ''}

    async def start_api(self,request):
        return await self.start_activity(None,await request.json())

    async def dashboard(self, request):
        status=self.status()
        now=datetime.now(ZONE)
        job=getattr(self,'_activity_job',None)
        return {**status,'server_time':time.time(),'timezone':'Asia/Shanghai',
                'job_running':bool(job and not job.done()),
                'config':{**DEFAULTS,**dict(self.config)},
                'emotion': self.emotion_dashboard(),
                'life_profile': self.life_profile(),
                'dimensions':[row for row in self.affect.read() if row['dimension'].startswith('vl_')],
                'activities':list(reversed(self.state.get('activities',[]))),
                'diaries':self.diary(limit=100)['items'],
                'style_guidance': self.state.get('style_guidance'),
                'style_error': self.state.get('style_error', ''),
                'feeling_draft': self.state.get('feeling_draft'),
                'feeling_error': self.state.get('feeling_error', ''),
                'preparing_feeling': bool(getattr(self, '_preparing_feeling', None)),
                'last_experience': self.state.get('last_experience'),
                'interests': self.interests(), 'knowledge': self.knowledge()[:30],
                'conditions':self.condition_status(),'state_catalog':self.runtime.states.list(),
                'forks':[row for row in self.runtime.agents.list() if row.get('ephemeral') and row.get('plugin_id')==self.id]}

    async def diary_detail(self,request):
        return self.diary(action='read',id=request.path_params['identifier'])

    async def _status(self, invocation, args):
        return self.status()

    async def _diary(self, invocation, args):
        return self.diary(**args)

    def view(self):
        activities = [{'id': 'a' + str(index),
                       'at': datetime.fromtimestamp(row['at'], ZONE).strftime('%m-%d %H:%M'),
                       'kind': KIND_LABELS.get(row['kind'], row['kind']),
                       'source': SOURCE_LABELS.get(row['source'], row['source']),
                       'outcome': OUTCOME_LABELS.get(row['outcome'], row['outcome']),
                       'mood': row.get('mood', ''), 'energy': row.get('energy', ''),
                       'thought': row.get('thought', '')}
                      for index, row in enumerate(reversed(self.state.get('activities', [])))]
        diary = [{'id': row['id'], 'title': row['data'].get('title', ''),
                  'at': datetime.fromtimestamp(row['data'].get('at', 0), ZONE).strftime('%Y-%m-%d %H:%M'),
                  'preview': row['data'].get('content', '')[:120]} for row in self._diary_rows(100)]
        return {'data': {'activities': activities, 'diary': diary}}

    async def manage(self, payload):
        if payload.get('section') == 'diary' and payload.get('action') == 'remove':
            return self.calendars.delete(payload['key'])
        raise ValueError('不支持的操作')