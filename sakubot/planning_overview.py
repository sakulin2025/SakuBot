"""Read-only projection of the clocks and active arrangements for the console."""
import time
from datetime import datetime

from .system.arrangements.rules import in_window, local_day


def single_condition(states, conditions):
    if len(conditions) != 1:
        return None
    condition = conditions[0]
    identifier = condition['state_id']
    try:
        state = states.read(identifier)
    except ValueError:
        state = {}
    return {
        'name': state.get('name', identifier),
        'status': condition['status'],
        'operator': condition['operator'],
        'expected': condition['expected'],
        'labels': state.get('values', {}),
    }


def overview(arrangements, timers, *, now=None):
    now = time.time() if now is None else now
    config = arrangements.config()
    data = config['data']
    local, _, end = local_day(now, data['timezone'])
    reason, conditions = arrangements.global_status(data, now, local)
    active = [{'id': item['id'], 'name': item['data']['name']} for item in arrangements.items() if item['data']['enabled']]
    items = [{**timer, 'kind': 'timer'} for timer in timers.upcoming(now, end)]
    if not reason and active and config['next_at'] is not None:
        due = max(now, config['next_at'])
        if due < end and in_window(data, datetime.fromtimestamp(due, local.tzinfo)):
            items.append({'id': 'random', 'kind': 'random', 'at': due})
            items.sort(key=lambda item: item['at'])
    return {
        'timezone': data['timezone'],
        'status': reason or 'running',
        'condition': single_condition(arrangements.runtime.states, conditions['items']) if reason == 'conditions' else None,
        'items': items,
        'arrangements': active,
    }
