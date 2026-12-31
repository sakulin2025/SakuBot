"""One time calculation path for persisted timer sources."""
import re
from sakubot.local_time import local_zone
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULTS = {'name': '', 'enabled': True, 'timing': 'interval', 'interval_seconds': 300,
            'daily_time': '', 'at': '', 'timezone': None}


def zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError('时区无效，请使用 IANA 时区名称') from None


def next_daily(clock, zone_name, after):
    if not isinstance(clock, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', clock):
        raise ValueError('每日时间格式须为 HH:MM')
    tz = zone(zone_name)
    hour, minute = map(int, clock.split(':'))
    day = datetime.fromtimestamp(after, tz).date()
    for offset in range(370):
        date = day + timedelta(days=offset)
        local = datetime(date.year, date.month, date.day, hour, minute, tzinfo=tz, fold=0)
        if local.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != local.replace(tzinfo=None):
            continue
        if local.timestamp() > after:
            return local.timestamp()
    raise ValueError('无法计算下一次每日触发时间')


def calculate(data, after):
    if data['timing'] == 'interval':
        return after + data['interval_seconds']
    if data['timing'] == 'daily':
        return next_daily(data['daily_time'], data['timezone'], after)
    try:
        at = datetime.fromisoformat(data['at'].replace('Z', '+00:00'))
        if at.tzinfo is None:
            raise ValueError()
        return at.timestamp()
    except (ValueError, AttributeError, TypeError, OverflowError):
        raise ValueError('一次性时间须为带时区的 ISO 8601 时间') from None


def validate(patch, previous=None):
    if not isinstance(patch, dict) or patch.keys() - DEFAULTS.keys():
        raise ValueError('定时源配置字段无效；执行动作请放入 bindings')
    data = {**DEFAULTS, 'timezone': local_zone().key, **(previous or {}), **patch}
    if not isinstance(data['name'], str) or not data['name'].strip():
        raise ValueError('请填写定时任务名称')
    data['name'] = data['name'].strip()
    if type(data['enabled']) is not bool or data['timing'] not in ('interval', 'daily', 'once'):
        raise ValueError('启停或定时方式无效')
    zone(data['timezone'])
    if data['timing'] == 'interval':
        if previous and previous['timing'] != 'interval' and 'interval_seconds' not in patch:
            data['interval_seconds'] = 300
        value = data['interval_seconds']
        if type(value) is not int or not 30 <= value <= 31536000:
            raise ValueError('间隔须为 30～31536000 秒')
        data.update(daily_time='', at='')
    elif data['timing'] == 'daily':
        if previous and previous['timing'] != 'daily' and 'daily_time' not in patch:
            data['daily_time'] = '09:00'
        data.update(interval_seconds=0, at='')
    else:
        data.update(interval_seconds=0, daily_time='')
        stamp = calculate(data, 0)
        data['at'] = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    calculate(data, 0)
    return data


def signature(data):
    return tuple(data[key] for key in ('timing', 'interval_seconds', 'daily_time', 'at', 'timezone'))
