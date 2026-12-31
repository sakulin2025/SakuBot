"""Page schedule definitions by their first matching occurrence."""
from sakubot.local_time import local_zone
from collections import defaultdict
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .recurrence import dt, iter_occurrences


def schedule_page(service, *, page=1, page_size=20, calendar_id=None, query='',
                  include_cancelled=False, start='', end=''):
    if page < 1 or not 1 <= page_size <= 100:
        raise ValueError('分页参数无效')
    if bool(start) != bool(end):
        raise ValueError('请选择开始和结束时间')
    zone = local_zone()
    lower, upper = (dt(start, zone), dt(end, zone)) if start else (datetime.now(UTC), None)
    if upper is not None and upper < lower:
        raise ValueError('结束时间不能早于开始时间')

    overrides = defaultdict(dict)
    for doc in service.documents(namespace='calendar'):
        if doc['key'] == 'override':
            overrides[doc['ref'].rpartition('@')[0]][doc['ref']] = doc['value']

    query = query.strip().casefold()
    matches = []
    for row in service.list('schedule', calendar_id):
        data = row['data']
        if data.get('visible') is False or (data.get('cancelled') and not include_cancelled):
            continue
        if query and not any(query in str(field).casefold() for field in (
            row['id'], data.get('title', ''), data.get('description', ''), data.get('category', ''),
        )):
            continue
        match = first_match(row, lower, upper, overrides.get(row['id'], {}), include_cancelled)
        if match is not None:
            at, cancelled = match
            matches.append((at, {**row, 'matched_start': at.isoformat(), 'matched_cancelled': cancelled}))

    matches.sort(key=lambda item: (item[0].timestamp(), item[1]['id']))
    total = len(matches)
    page = min(page, max(1, (total + page_size - 1) // page_size))
    offset = (page - 1) * page_size
    return {'items': [row for _, row in matches[offset:offset + page_size]],
            'total': total, 'page': page, 'page_size': page_size}


def first_match(row, lower, upper, overrides, include_cancelled):
    zone = ZoneInfo(row['data'].get('timezone', local_zone().key))
    begin = lower.astimezone(zone).date()
    finish = upper.astimezone(zone).date() if upper is not None else date.max
    lower = lower.astimezone(UTC)
    upper = upper.astimezone(UTC) if upper is not None else None

    def candidate(occurrence, override):
        cancelled = bool(row['data'].get('cancelled') or override.get('cancelled'))
        if override.get('visible') is False or (cancelled and not include_cancelled):
            return None
        at = dt(override.get('start', occurrence['start']), zone)
        instant = at.astimezone(UTC)
        if (instant > lower if upper is None else lower <= instant <= upper):
            return at, cancelled
        return None

    matches = []
    for occurrence in iter_occurrences(row, begin, finish, include_cancelled=include_cancelled):
        override = overrides.get(occurrence['id'], {})
        if 'start' in override:
            continue  # Rescheduled occurrences are compared separately in their effective order.
        match = candidate(occurrence, override)
        if match is not None:
            matches.append(match)
            break

    for ref, override in overrides.items():
        if 'start' not in override:
            continue
        original = date.fromisoformat(ref.rpartition('@')[2])
        occurrence = next((item for item in iter_occurrences(row, original, original,
                          include_cancelled=include_cancelled) if item['id'] == ref), None)
        if occurrence is not None:
            match = candidate(occurrence, override)
            if match is not None:
                matches.append(match)
    return min(matches, key=lambda match: match[0].timestamp(), default=None)
