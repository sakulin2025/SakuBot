"""Admission policy for the shared main conversation. No waits or per-run enqueue tokens."""
import time

from .wake_routing import identity, metadata

MODES = {'same_source_boundary': 'same_source', 'next_boundary': 'any'}
POLICIES = ('isolated', 'same_source', 'correlated', 'any')


def admission(insertion, merge, group):
    if not isinstance(insertion, str) or insertion not in ('queue', 'boundary', *MODES):
        raise ValueError('唤醒插入模式无效')
    if merge is None:
        merge = MODES.get(insertion, 'same_source' if insertion == 'boundary' else 'isolated')
    if merge not in POLICIES or (insertion in MODES and MODES[insertion] != merge):
        raise ValueError('唤醒合并策略无效')
    if not isinstance(group, str) or len(group) > 256 or (not group.strip() if merge == 'correlated' else group):
        raise ValueError('关联唤醒须指定非空 group，其他策略不能指定 group')
    if merge == 'isolated' and insertion != 'queue':
        raise ValueError('独立唤醒必须排队')
    result = {'wake_merge': merge}
    if insertion != 'queue':
        result['insertion_mode'] = insertion
    if group:
        result['wake_group'] = group
    return result


def policy(data):
    # Old pending events may have an insertion_run_id. It no longer controls admission.
    return data.get('wake_merge', MODES.get(data.get('insertion_mode'), 'isolated'))


def protected(data):
    return any(data.get(k) for k in ('temporary_wake', 'retry_from_run', 'startup_wake',
                                     'resumed_after_restart', 'reply_target', 'wake_submitted'))


def route(data):
    return (data.get('send_result_to_source', True), data.get('endpoint_channel'),
            data.get('source_trusted_at_receive'), data.get('script_chain', []), data.get('wake_owner'))


def compatible(head, first, active, row, data, *, startup=False):
    if protected(first) or protected(data) or route(data) != route(first):
        return False
    if not startup and data.get('insertion_mode') not in (*MODES, 'boundary'):
        return False
    kind, candidate = policy(first), policy(data)
    if kind == 'correlated':
        return (candidate == kind and identity(row) == identity(head)
                and row['source'] == head['source'] and row['actor'] == head['actor']
                and first.get('wake_group') and data.get('wake_group') == first['wake_group']
                and data.get('origin_agent') == first.get('origin_agent'))
    return (kind in ('same_source', 'any') and candidate in ('same_source', 'any')
            and (identity(row) == active or kind == candidate == 'any'))


def waiting(runtime, row, data):
    current = runtime.current_run or {}
    head = getattr(runtime, '_active_wake', None)
    if not head or current.get('_temporary_wake') or row['id'] <= head['id']:
        return False
    return compatible(head, metadata(head), current.get('wake_source') or identity(head), row, data)


def absorbable_wakes(runtime, invocation, *, startup=False):
    current = runtime.current_run or {}
    state = invocation.metadata
    events = state.get('wake_events', [])
    if (not events or current.get('_temporary_wake') or state.get('_temporary_wake')
            or state.get('resumed_from_run') or state.get('_remaining_tool_rounds') == 0):
        return []
    head = events[0]
    first = metadata(head)
    kind = policy(first)
    if protected(first) or kind == 'isolated':
        return []
    active = current.get('wake_source') or identity(events[-1])
    settings = runtime.config.settings.conversation
    priority = (kind == 'correlated' or (settings.wake_insertion == 'same_source_boundary'
                and settings.same_source_priority and kind == 'same_source'))
    rows = runtime.store.rows("""SELECT * FROM events WHERE kind='wake' AND target='main'
        AND status='pending' AND (expires=0 OR expires>?) AND id>? ORDER BY id""",
        (time.time(), head['id']))
    result = []
    for row in rows:
        if compatible(head, first, active, row, metadata(row), startup=startup):
            if kind == 'any' and result and identity(row) != identity(result[0]):
                break
            result.append(row)
        elif not priority:
            break
    return result


def claim_batch(runtime, invocation, *, startup=False):
    """Transition all chosen rows together before running activation callbacks."""
    rows = absorbable_wakes(runtime, invocation, startup=startup)
    if not rows:
        return []
    run = invocation.run_id
    now = time.time()
    claimed = []
    db = runtime.store.db
    with db:
        for row in rows:
            saved = db.execute("""UPDATE events SET status='running',
                meta=json_set(meta,'$.absorbed_run_id',?,'$.wake_run_id',?,'$.absorbed_at',?)
                WHERE id=? AND status='pending' AND (expires=0 OR expires>?) RETURNING *""",
                (run, run, now, row['id'], now)).fetchone()
            if saved:
                claimed.append(dict(saved))
    invocation.metadata.setdefault('absorbed_events', []).extend(row['id'] for row in claimed)
    return claimed
