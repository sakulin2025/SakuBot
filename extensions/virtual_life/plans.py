"""Persistent options for the main Agent's voluntary activities."""

import random
import time
import uuid
from datetime import datetime, time as clock_time

import jsonschema

from sakubot.plugin import object_schema

from .routine import CLOCK, ZONE


PLAN_FIELDS = {
    'title': {'type': 'string', 'maxLength': 120, 'description': '规划标题'},
    'guidance': {'type': 'string', 'maxLength': 4000, 'description': '供当次活动参考的内容'},
    'priority': {'type': 'integer', 'minimum': -100, 'maximum': 100,
                 'description': '值越高越优先；在有效的最高优先级中随机选择'},
    'lifetime': {'type': 'string', 'enum': ['once', 'permanent'],
                 'description': 'once 选用一次，permanent 可重复选用'},
    'daily_limit': {'type': 'integer', 'minimum': 0, 'default': 0,
                    'description': '每日最多选用次数，按北京时间自然日计算；0 表示不限'},
    'start': {'type': 'string', 'pattern': r'^(?:' + CLOCK.pattern + r')?$',
              'description': '每日开始时刻 HH:MM，北京时间；与 end 一起留空表示不限时段'},
    'end': {'type': 'string', 'pattern': r'^(?:' + CLOCK.pattern + r')?$',
            'description': '每日结束时刻 HH:MM，可跨午夜'},
    'expires_at': {'type': 'string', 'maxLength': 64,
                   'description': '最迟有效时间，ISO 8601；省略时区按北京时间，留空表示无截止日期'},
    'min_energy': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '精力下限，默认 0'},
    'min_loneliness': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': '孤独感下限，默认 0'},
    'state_conditions': {
        'type': 'array', 'maxItems': 20, 'description': '同时满足的系统状态条件，状态未知时不选用',
        'items': object_schema({
            'state_id': {'type': 'string', 'minLength': 1},
            'operator': {'type': 'string', 'enum': ['eq', 'ne']},
            'value': {'description': '期望值，按系统状态实际类型填写'},
        }, ('state_id', 'operator', 'value')),
    },
}
PLAN_SCHEMA = object_schema({
    'action': {'type': 'string', 'enum': ['list', 'save', 'delete']},
    'id': {'type': 'string', 'description': '保存时省略为新增；编辑、删除使用已有 ID'},
    **PLAN_FIELDS,
})
VALIDATE = jsonschema.Draft202012Validator(PLAN_SCHEMA)


def expiration(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('截止时间须为 ISO 8601 日期时间') from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=ZONE)


def within_window(plan, now):
    if not plan['start']:
        return True
    clock = now.time()
    start, end = clock_time.fromisoformat(plan['start']), clock_time.fromisoformat(plan['end'])
    return start <= clock < end if start < end else clock >= start or clock < end


def daily_usage(record, day):
    usage = record.get('_usage', {})
    return usage['count'] if usage.get('day') == day else 0


def plan_view(record, day):
    plan = {key: value for key, value in record.items() if key != '_usage'}
    return {**plan, 'daily_limit': plan.get('daily_limit', 0), 'used_today': daily_usage(record, day)}


class LifePlans:
    def setup_plans(self):
        self.skill_handler(
            'virtual_life_plans',
            '列出、保存或删除自主活动规划。规划可指定有效期、生效条件、优先级与每日最多次数，抽到的内容只作参考。'
            '编辑只传要修改的字段；已使用的一次性规划会留作记录，可新建条目重新安排。',
            PLAN_SCHEMA,
            self.plan_tool,
            audience='main',
         skill='basics', tool_exposure='internal')
        self.api('plans', self.plan_list_api)
        self.api('plans', self.plan_edit_api, methods=('POST',))

    def plan_records(self):
        return sorted(self.state.get('plans', []), key=lambda row: (bool(row['consumed_at']), -row['priority']))

    def plans(self, now=None):
        day = (now or datetime.now(ZONE)).astimezone(ZONE).date().isoformat()
        return [plan_view(row, day) for row in self.plan_records()]

    def select_plan(self, now, *, energy, loneliness):
        now = now.astimezone(ZONE)
        eligible = []
        for row in self.plans(now):
            if row['consumed_at'] or energy < row['min_energy'] or loneliness < row['min_loneliness']:
                continue
            if eligible and row['priority'] < eligible[0]['priority']:
                break
            if row['daily_limit'] and row['used_today'] >= row['daily_limit']:
                continue
            deadline = expiration(row['expires_at'])
            if (deadline and now >= deadline) or not within_window(row, now):
                continue
            if self.runtime.states.conditions(row['state_conditions'])['matched']:
                eligible.append(row)
        return random.choice(eligible) if eligible else None

    def record_plan_use(self, identifier, now):
        rows = self.plan_records()
        row = next((record for record in rows if record['id'] == identifier), None)
        if row is None:
            return
        day = now.astimezone(ZONE).date().isoformat()
        row['_usage'] = {'day': day, 'count': daily_usage(row, day) + 1}
        self.state.set('plans', rows)

    def consume_plan(self, plan):
        if not plan or plan['lifetime'] != 'once':
            return
        rows = self.plan_records()
        for row in rows:
            if row['id'] == plan['id'] and row['lifetime'] == 'once' and not row['consumed_at']:
                row['consumed_at'] = time.time()
                self.state.set('plans', rows)
                return

    async def plan_tool(self, invocation, args):
        return self.update_plans(args)

    async def plan_list_api(self, request):
        return {'items': self.plans()}

    async def plan_edit_api(self, request):
        return self.update_plans(await request.json())

    def update_plans(self, data):
        try:
            VALIDATE.validate(data)
        except jsonschema.ValidationError as exc:
            field = '.'.join(map(str, exc.absolute_path))
            raise ValueError('规划字段无效' + ('：' + field if field else '')) from None
        action = data.get('action', 'list')
        if action == 'list':
            return {'items': self.plans()}
        rows = self.plan_records()
        identifier = data.get('id', '')
        existing = next((row for row in rows if row['id'] == identifier), None)
        if (identifier or action == 'delete') and existing is None:
            raise ValueError('规划不存在')
        if action == 'delete':
            self.state.set('plans', [row for row in rows if row['id'] != identifier])
            return {'ok': True, 'id': identifier}

        plan = dict(existing) if existing else {
            'id': uuid.uuid4().hex, 'title': '', 'guidance': '', 'priority': 0, 'lifetime': 'once',
            'start': '', 'end': '', 'expires_at': '', 'min_energy': 0, 'min_loneliness': 0,
            'state_conditions': [], 'consumed_at': None, 'daily_limit': 0,
        }
        plan.update({key: data[key] for key in PLAN_FIELDS if key in data})
        for key in ('title', 'guidance'):
            plan[key] = plan[key].strip()
        if not plan['title'] or not plan['guidance']:
            raise ValueError('规划须填写标题和内容')
        start, end = plan['start'], plan['end']
        if bool(start) != bool(end) or (start and start == end):
            raise ValueError('生效开始与结束时间须同时填写且不同')
        expiration(plan['expires_at'])
        if plan['lifetime'] == 'permanent':
            plan['consumed_at'] = None
        self.state.set('plans', [row for row in rows if row['id'] != plan['id']] + [plan])
        return {'ok': True, 'plan': plan_view(plan, datetime.now(ZONE).date().isoformat())}
