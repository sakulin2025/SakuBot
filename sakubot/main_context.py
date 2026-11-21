"""Persist the main model's conversation in admission order, independently of event arrival."""
import json
import time

from .store import encode
from .wake_content import normalize_legacy_message
from .wake_routing import is_source_notice, notice_message


def next_position(store):
    return store.one('SELECT coalesce(max(position),0)+1 AS position FROM main_context_turns WHERE position>0')['position']


def recorded_messages(runtime, event):
    saved = json.loads(event['messages']) if event.get('messages') else {}
    if isinstance(saved, list):
        saved = {'after': saved}
    if 'active' in saved:
        return [*saved.get('before', []), *saved['active'], *saved.get('after', [])]
    notice = notice_message(event) if runtime.config.settings.conversation.source_change_enabled else None
    notices = [notice] if notice and not notice.get('_temporary') else []
    return [*saved.get('before', []), *notices, runtime.main_event_message(event), *saved.get('after', [])]


def admit(runtime, cutoff, exclude_event_id):
    store = runtime.store
    rows = store.rows("""
        SELECT e.*, t.messages FROM events e
        LEFT JOIN main_context_turns t ON t.event_id=e.id
        WHERE e.id>? AND e.id!=? AND coalesce(t.position,0)=0
          AND coalesce(json_extract(e.meta,'$.exclude_context'),0)=0
          AND coalesce(json_extract(e.meta,'$.exclude_main'),0)=0
          AND (e.kind!='wake' OR e.status NOT IN ('pending','running','cancelled','expired'))
          AND NOT EXISTS (
            SELECT 1 FROM main_context_turns r WHERE r.run_id!=''
              AND r.run_id=json_extract(e.meta,'$.absorbed_run_id'))
          AND NOT EXISTS (
            SELECT 1 FROM main_context_turns r WHERE r.response_id!=''
              AND r.response_id=json_extract(e.meta,'$.response_id'))
        ORDER BY e.id
    """, (cutoff, exclude_event_id))
    if rows:
        position = next_position(store)
        values = [(event['id'], encode({'active': recorded_messages(runtime, event)}), position + index)
                  for index, event in enumerate(rows)]
        with store.db:
            store.db.executemany("""INSERT INTO main_context_turns(event_id,run_id,response_id,messages,position)
                VALUES (?,'','',?,?) ON CONFLICT(event_id) DO UPDATE SET
                messages=excluded.messages,position=excluded.position""", values)


def load(runtime, exclude_event_id=0):
    store = runtime.store
    memo = store.kv_get('agent:main-summary', {'cutoff': 0, 'text': ''})
    # Forks use the last admitted history while a main turn is underway.
    if exclude_event_id or not runtime.current_run:
        admit(runtime, memo['cutoff'], exclude_event_id)
    rows = store.rows("""
        SELECT t.event_id,t.position,t.messages FROM main_context_turns t
        JOIN events e ON e.id=t.event_id
        WHERE t.position>? AND t.event_id>? AND t.event_id!=?
          AND coalesce(json_extract(e.meta,'$.exclude_context'),0)=0
          AND coalesce(json_extract(e.meta,'$.exclude_main'),0)=0
          AND (e.kind!='wake' OR e.status NOT IN ('pending','running','cancelled','expired'))
        ORDER BY t.position
    """, (memo.get('position', 0), memo['cutoff'], exclude_event_id))
    show_source_notices = runtime.config.settings.conversation.source_change_enabled
    messages = [
        {**normalize_legacy_message(row), '_event_id': row.get('_event_id', entry['event_id']), '_history_position': entry['position']}
        for entry in rows for row in json.loads(entry['messages']).get('active', [])
        if show_source_notices or not is_source_notice(row)
    ]
    return memo, messages


def turn_messages(messages, invocation):
    active = next((index for index, row in enumerate(messages) if row.get('_active_event')), None)
    if active is None:
        return None
    pending = invocation.metadata.get('_main_injected', [])
    # Before the wake marker, only pending persistent injections belong to this
    # turn. Earlier prompt rows already have their own positions.
    return [
        {key: value for key, value in row.items() if not key.startswith('_') or key in ('_event_id', '_summary', '_source_notice')}
        for row in [*pending, *messages[active:]]
        if row.get('role') in ('user', 'assistant', 'tool') and not row.get('_temporary')
    ]


def complete(runtime, event, invocation, messages, result):
    store = runtime.store
    turn = turn_messages(messages, invocation)
    response_id = invocation.metadata.get('response_id', '') if result.strip() else ''
    event_ids = [event['id'], *invocation.metadata.get('absorbed_events', [])]
    with store.db:
        if turn is not None:
            store.db.execute("""INSERT INTO main_context_turns(event_id,run_id,response_id,messages,position)
                VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                run_id=excluded.run_id,response_id=excluded.response_id,messages=excluded.messages,
                position=CASE WHEN main_context_turns.position=0 THEN excluded.position ELSE main_context_turns.position END""",
                (event['id'], invocation.run_id, response_id, encode({'active': turn}), next_position(store)))
        store.db.executemany("UPDATE events SET status='done' WHERE id=? AND status='running'", [(identifier,) for identifier in event_ids])
        store.db.execute("UPDATE runs SET status='done',finished=? WHERE id=?", (time.time(), invocation.run_id))
    for identifier in event_ids:
        runtime.chat.event(store.one('SELECT * FROM events WHERE id=?', (identifier,)))
