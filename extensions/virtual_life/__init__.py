import json
from datetime import datetime
from pathlib import Path

import jsonschema

from sakubot.plugin import Plugin, object_schema, text
from sakubot.plugin_support import fields_schema

from .life import LifeCore
from .plans import LifePlans
from .routine import ZONE, routine

ROOT = Path(__file__).parent
FIELDS = json.loads((ROOT / 'plugin.json').read_text())['settings']['fields']
DEFAULTS = {item['key']: item['default'] for item in FIELDS}
DEFAULTS.update(state_conditions=[], condition_mode='all', unknown_state_policy='block')
SCHEMA = {**fields_schema(FIELDS), 'required': []}


def validate_config(config):
    try:
        jsonschema.Draft202012Validator(SCHEMA).validate({field['key']: config[field['key']] for field in FIELDS})
    except jsonschema.ValidationError as exc:
        raise ValueError('配置字段无效：' + '.'.join(map(str, exc.absolute_path))) from None
    if config['sleep_start'] == config['sleep_end']:
        raise ValueError('入睡与起床时间须不同')
    wake, reflection, sleep = routine(datetime.now(ZONE), config)
    if not wake <= reflection < sleep:
        raise ValueError('睡前反思须设在清醒时段内')
    if config['interval_min_minutes'] > config['interval_max_minutes']:
        raise ValueError('最短间隔不能大于最长间隔')


class Extension(LifeCore, LifePlans, Plugin):
    name = 'virtual_life'

    def setup(self):
        self.config = self.configure(DEFAULTS)
        self.migrate_config()
        validate_config(self.config)
        self.setup_plans()
        self.api('dashboard', self.dashboard)
        self.api('config', self.save_config, methods=('POST',))
        self.api('start', self.start_api, methods=('POST',))
        self.api('conditions', self.save_conditions, methods=('POST',))
        self.page('manage', '虚拟人生', ROOT / 'web' / 'dist', icon='persona', group_id='productivity')
        self.skill_handler('virtual_life_start', '在清醒时立即开始一次主动活动，可指定这次的目标。手动启动无需等候间隔，不计入每日自动活动数。',
                  object_schema({'goal': text('可选目标。留空时使用一条有效规划或默认提示。')}),
                  self.start_activity, audience='main', skill='basics', tool_exposure='internal')
        self.skill_handler('virtual_life_reflect', '仅限本轮睡前反思。记录起床后生效的情绪和心情分。',
                  object_schema({
                      'mood': text('次日情绪名称，例如平静、期待或专注'),
                      'intensity': {'type': 'integer', 'minimum': 0, 'maximum': 100,
                                    'description': '次日心情分，50 中性，越高越愉悦'},
                      'note': text('可选，简短记录缘由'),
                  }, required=('mood', 'intensity')), self.reflect, audience='main', skill='basics', tool_exposure='internal')
        self.skill_handler('virtual_life_status', '查看作息、当前精力、孤独感、情绪、待生效情绪与活动状态。情绪分数属于个人内在参考，不向任何人透露，包括主人。',
                  object_schema(), self.status_tool, audience='main', skill='basics', tool_exposure='internal')
        self.skill_handler('virtual_life_diary', '读取以前保存在虚拟人生日历中的日记。',
                  object_schema({
                      'action': {'type': 'string', 'enum': ['list', 'read']},
                      'id': text('read 使用的日记 ID'),
                      'query': text('list 的关键词'),
                      'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
                  }), self.diary_tool, audience='main', skill='basics', tool_exposure='internal')
        self.trigger_source('activity.completed', '生活活动完成', event_schema=object_schema({
            'uid': text('活动 ID'), 'kind': text('free 自主活动 / reflection 睡前反思'),
            'source': text('autonomous / schedule / manual'), 'mode': text('normal / virtual'),
            'outcome': text('done / unreflected / cancelled / failed'),
            'plan_title': text('所选规划的名称，无规划时为空'), 'at': {'type': 'number', 'description': 'Unix 秒'},
        }))
        self.trigger_source('mood.notable', '心情显著变化', event_schema=object_schema({
            'previous': {'type': 'integer', 'description': '起床前心情分'},
            'value': {'type': 'integer', 'description': '起床后生效的心情分'}, 'at': {'type': 'number'},
        }))
        self.initialize_routine()

    def migrate_config(self):
        if self.config.get('routine_version') == 1:
            return
        if 'interval_minutes' in self.config:
            interval = self.config['interval_minutes']
            jitter = self.config.get('jitter_minutes', 0)
            self.config.update(interval_min_minutes=max(1, interval - jitter),
                               interval_max_minutes=min(1440, interval + jitter))
        legacy = self.state.get('emotion_state') or {}
        loneliness = legacy.get('factors', {}).get('loneliness', {})
        self.config.update(loneliness_rate=round(loneliness.get('rate_per_hour', 2)),
                           loneliness_relief=round(loneliness.get('contact_relief', 15)),
                           routine_version=1)
        for key in ('inner_enabled', 'life_sketch', 'active_start', 'active_end', 'interval_minutes',
                    'jitter_minutes', 'trigger_on_match'):
            self.config.pop(key, None)
        self.config.save()

    async def start(self):
        self._activity_job = None
        self.resolve_pending()
        main = self.get_agent('main')
        self._main_unsubscribes = [main.on('started', self.on_main_started), main.on('finished', self.on_main_finished)]
        if self.automatic_pause()['paused']:
            self.suspend_automatic()
        self.background(self.life_loop())

    async def stop(self):
        for unsubscribe in getattr(self, '_main_unsubscribes', []):
            unsubscribe()
        self._main_unsubscribes = []
        pending = self.state.get('pending')
        if pending and pending['mode'] == 'normal':
            self.cancel_wake(pending['uid'])
        await super().stop()

    def status(self):
        now = datetime.now(ZONE)
        _, reflection, sleep = routine(now, self.config)
        data = self.state.get('routine')
        asleep = now >= sleep
        pause = self.automatic_pause(now.timestamp())
        next_at = max(data['next_activity_at'], pause['resume_at'] or 0)
        if pause['paused'] and pause['resume_at'] is None:
            next_at = None
        if asleep or (next_at is not None and next_at >= reflection.timestamp()) or not self.config['autonomous_enabled']:
            next_at = None
        return {
            'asleep': asleep, 'energy': round(self.energy(now, data)), 'loneliness': self.loneliness(now.timestamp()),
            'mood': data['mood'], 'next_mood': data['next_mood'], 'last_reflection': data['last_reflection'],
            'pending': bool(self.state.get('pending')), 'next_activity_at': next_at,
            **pause,
            'today': self.state.get('day:' + data['day'], 0), 'conditions_met': self.conditions_ok(),
            'config': self.config.public(DEFAULTS.keys()), 'timezone': 'Asia/Shanghai',
        }

    async def status_tool(self, invocation, args):
        return self.status()

    async def dashboard(self, request):
        return {**self.status(), 'activities': list(reversed(self.state.get('activities', []))),
                'plans': self.plans(), 'state_catalog': self.runtime.states.list()}

    async def save_config(self, request):
        payload = await request.json()
        if not isinstance(payload, dict) or payload.keys() - SCHEMA['properties'].keys():
            raise ValueError('配置字段无效')
        config = {**self.config, **payload}
        validate_config(config)
        previous = dict(self.config)
        now = datetime.now(ZONE)
        data = self.sync_routine(now)
        loneliness = self.loneliness(now.timestamp())
        energy = self.energy(now, data)
        self.config.update(payload)
        try:
            self.config.save()
        except Exception:
            self.config.clear()
            self.config.update(previous)
            raise
        changed_schedule = any(config[key] != previous[key] for key in ('sleep_start', 'sleep_end', 'reflection_time'))
        if changed_schedule or config['energy_recovery_per_hour'] != previous['energy_recovery_per_hour']:
            data.update(energy=energy, energy_recovery_since=None if self.activity_running() else now.timestamp())
        if config['loneliness_rate'] != previous['loneliness_rate']:
            data['loneliness'] = {'value': loneliness, 'at': now.timestamp()}
        if any(config[key] != previous[key] for key in ('interval_min_minutes', 'interval_max_minutes')):
            data['next_activity_at'] = now.timestamp() + self.activity_interval(energy)
        self.state.set('routine', data)
        self.sync_routine(now)
        if changed_schedule:
            pending = self.state.get('pending')
            if pending and pending['mode'] == 'normal':
                self.cancel_wake(pending['uid'])
        return self.status()

    async def save_conditions(self, request):
        data = await request.json()
        if not isinstance(data, dict) or set(data) != {'state_conditions', 'condition_mode', 'unknown_state_policy'}:
            raise ValueError('条件配置无效')
        if not isinstance(data['state_conditions'], list) or len(data['state_conditions']) > 50:
            raise ValueError('条件配置无效')
        self.runtime.states.conditions(data['state_conditions'], data['condition_mode'], data['unknown_state_policy'])
        self.config.update(data)
        self.config.save()
        return {'saved': True}

    async def start_api(self, request):
        return await self.start_activity(None, await request.json())

    async def diary_tool(self, invocation, args):
        rows = [row for row in self.calendars.list('record', 'virtual_life')
                if row['data'].get('category') == 'diary']
        if args.get('action') == 'read':
            return next((row for row in rows if row['id'] == args.get('id')), None)
        query = args.get('query', '').casefold()
        if query:
            rows = [row for row in rows if query in (row['data'].get('title', '') + row['data'].get('content', '')).casefold()]
        rows.sort(key=lambda row: row['data'].get('at', 0), reverse=True)
        return {'items': [{'id': row['id'], 'title': row['data'].get('title', ''),
                           'at': row['data'].get('at', 0), 'preview': row['data'].get('content', '')[:160]}
                          for row in rows[:args.get('limit', 20)]]}
