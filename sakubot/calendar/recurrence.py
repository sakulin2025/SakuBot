"""Date-local recurrence expansion; stored objects remain ordinary dictionaries."""
from sakubot.local_time import local_zone
from calendar import monthrange
from datetime import date,datetime,timedelta,time
from zoneinfo import ZoneInfo


def dt(value,zone):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def validate(data):
    if 'visible' in data and type(data['visible']) is not bool:raise ValueError('visible须为布尔值')
    zone=ZoneInfo(data.get('timezone',local_zone().key))
    start=dt(data['start'],zone)
    end=dt(data.get('end',data['start']),zone)
    if end<start:raise ValueError('结束时间不能早于开始时间')
    repeat=data.get('repeat') or {}
    if repeat.get('freq','none') not in ('none','daily','weekly','monthly','yearly'):raise ValueError('重复类型无效')
    if type(repeat.get('interval',1)) is not int or repeat.get('interval',1)<1:raise ValueError('重复间隔须为正整数')
    if repeat.get('count') is not None and (type(repeat['count']) is not int or repeat['count']<1):raise ValueError('重复次数须为正整数')
    if repeat.get('until'):date.fromisoformat(repeat['until'])
    if repeat.get('until_at'):dt(repeat['until_at'],zone)
    if any(type(day) is not int or day not in range(7) for day in repeat.get('weekdays',[])):raise ValueError('星期须为0至6')
    for day in repeat.get('exclude',[]):date.fromisoformat(day)
    if any(type(minutes) is not int or not 0<=minutes<=525600 for minutes in data.get('reminders',[])):raise ValueError('提醒分钟数须为0至525600')
    return start,end


def matching_days(start, begin, finish, repeat):
    freq = repeat.get('freq', 'none')
    interval = repeat.get('interval', 1)
    if freq == 'none':
        if begin <= start <= finish:
            yield start
        return
    if freq == 'daily':
        base, lower = start.toordinal(), begin.toordinal()
        first = base + ((lower - base + interval - 1) // interval) * interval
        for ordinal in range(first, finish.toordinal() + 1, interval):
            yield date.fromordinal(ordinal)
        return
    if freq == 'weekly':
        weekdays = sorted(set(repeat.get('weekdays', [start.weekday()])))
        if not weekdays:
            return
        week_one = start.toordinal() - start.weekday()
        lower, upper = begin.toordinal(), finish.toordinal()
        period = interval * 7
        first = week_one + (lower - week_one) // period * period
        for week in range(first, upper + 1, period):
            for day in weekdays:
                if lower <= week + day <= upper:
                    yield date.fromordinal(week + day)
        return
    months = interval * (12 if freq == 'yearly' else 1)
    base = start.year * 12 + start.month - 1
    lower = begin.year * 12 + begin.month - 1
    upper = finish.year * 12 + finish.month - 1
    first = base + ((lower - base + months - 1) // months) * months
    for number in range(first, upper + 1, months):
        year, month = divmod(number, 12)
        month += 1
        if start.day <= monthrange(year, month)[1]:
            day = date(year, month, start.day)
            if begin <= day <= finish:
                yield day


def iter_occurrences(row, begin, finish=date.max, *, include_cancelled=False):
    data=row['data']
    start,end=validate(data)
    if data.get('cancelled') and not include_cancelled:
        return
    repeat=data.get('repeat') or {}
    stop=min(finish,date.fromisoformat(repeat['until'])) if repeat.get('until') else finish
    first = start.date()
    count = repeat.get('count')
    duration = end - start
    # COUNT includes excluded dates. Counted rules must start at the definition.
    if not count:
        first = date.fromordinal(max(first.toordinal(), begin.toordinal() - duration.days - 1))
    until = dt(repeat['until_at'], start.tzinfo) if repeat.get('until_at') else None
    excluded = set(repeat.get('exclude', []))
    for number, day in enumerate(matching_days(start.date(), first, stop, repeat), 1):
        if count and number > count:
            break
        current = datetime.combine(day, start.timetz())
        if until and current > until:
            break
        occurrence_end = current + duration
        if day.isoformat() not in excluded and (occurrence_end.date() > begin or (
            occurrence_end.date() == begin and (occurrence_end.time() != time(0) or occurrence_end == current)
        )):
            yield {'id':row['id']+'@'+day.isoformat(),'schedule_id':row['id'],'calendar_id':row['calendar_id'],
                'subscription_id':row.get('subscription_id',''),'category':data.get('category',''),
                'title':data.get('title',''),'start':current.isoformat(),'end':occurrence_end.isoformat(),
                'all_day':data.get('all_day',False),'data':data,'version':row['version']}


def expand(row,begin,finish):
    return list(iter_occurrences(row, begin, finish))
