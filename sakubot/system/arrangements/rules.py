"""Validation and local-time predicates for the shared arrangement clock."""
import copy
import json
import math
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


CONDITIONS = {'state_conditions': [], 'condition_mode': 'all'}
CONFIG = {'enabled': True, 'start_time': '09:00', 'end_time': '23:00',
          'timezone': 'Asia/Shanghai', 'interval_minutes': 60, 'jitter_minutes': 15, **CONDITIONS}
ITEM = {'name': '', 'enabled': True, 'priority': 3, 'daily_max': 1,
        'start_time': None, 'end_time': None, **CONDITIONS}


def number(value, name, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or positive and value == 0:
        raise ValueError(name + ('须为有限正数' if positive else '须为有限非负数'))


def validate(patch, previous=None, *, config=False):
    defaults = CONFIG if config else ITEM
    if not isinstance(patch, dict) or patch.keys() - defaults.keys():
        raise ValueError('配置字段无效')
    data = {**copy.deepcopy(defaults), **(previous or {}), **copy.deepcopy(patch)}
    if type(data['enabled']) is not bool:
        raise ValueError('启停须为布尔值')
    start, end = data['start_time'], data['end_time']
    if not config and start is None and end is None:
        pass
    elif not all(isinstance(clock, str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', clock) for clock in (start, end)):
        raise ValueError('时间须同时填写为 HH:MM；单项不限时间时两者均为 null')
    if config:
        try:
            ZoneInfo(data['timezone'])
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise ValueError('时区须为有效 IANA 名称') from None
        number(data['interval_minutes'], '轮询间隔', positive=True)
        number(data['jitter_minutes'], '波动范围')
        if data['jitter_minutes'] >= data['interval_minutes']:
            raise ValueError('波动范围须小于轮询间隔')
        # Keep the sampled timestamp representable, including very large input.
        if not math.isfinite((data['interval_minutes'] + data['jitter_minutes']) * 60):
            raise ValueError('轮询间隔过大')
    else:
        if not isinstance(data['name'], str) or not data['name'].strip():
            raise ValueError('请填写安排名称')
        data['name'] = data['name'].strip()
        if type(data['priority']) is not int or not 1 <= data['priority'] <= 5:
            raise ValueError('抽中概率须为 1 至 5 的整数')
        limit = data['daily_max']
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError('每日最多次数须为正整数')
    if data['condition_mode'] not in ('all', 'any') or not isinstance(data['state_conditions'], list):
        raise ValueError('状态条件组合无效')
    for rule in data['state_conditions']:
        if not isinstance(rule, dict) or set(rule) != {'state_id', 'operator', 'value'}:
            raise ValueError('状态条件须含 state_id、operator、value')
        if not isinstance(rule['state_id'], str) or not rule['state_id'].strip() or rule['operator'] not in ('eq', 'ne'):
            raise ValueError('状态条件的 ID 或比较方式无效')
        try:
            json.dumps(rule['value'], allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            raise ValueError('状态条件值须为有限 JSON 值') from None
    return data


def in_window(data, local):
    start, end = data['start_time'], data['end_time']
    if start is None or start == end:
        return True
    clock = local.strftime('%H:%M')
    return start <= clock < end if start < end else clock >= start or clock < end


def local_day(now, zone):
    local = datetime.fromtimestamp(now, ZoneInfo(zone))
    begin = datetime.combine(local.date(), time(), local.tzinfo)
    end = datetime.combine(local.date() + timedelta(days=1), time(), local.tzinfo)
    return local, begin.timestamp(), end.timestamp()
