"""Read-only projections for the Event Center."""

import json
import math
import sqlite3
import zlib

from .trace_storage import read_object
from contextlib import closing


RUN_FIELDS = "coalesce(r.id,'') AS run_id, coalesce(r.summary,'') AS summary"
RUN_JOIN = """LEFT JOIN runs r ON r.id=coalesce(
    CASE WHEN json_valid(e.meta) THEN json_extract(e.meta,'$.absorbed_run_id') END,
    (SELECT own.id FROM runs own WHERE own.event_id=e.id ORDER BY own.started DESC LIMIT 1))"""


def attach_request_counts(rows):
    for row in rows:
        raw = row.pop('summary', '')
        if row['kind'] != 'wake':
            continue
        try:
            summary = json.loads(raw or '{}')
        except (TypeError, ValueError):
            summary = {}
        if not isinstance(summary, dict):
            summary = {}
        row['injection_count'] = summary.get('injection_count')
        row['tool_count'] = summary.get('tool_count')
    return rows


def list_events(store, before, limit, status, query, kind):
    rows = store.rows(f"""SELECT e.*, {RUN_FIELDS} FROM events e {RUN_JOIN}
      WHERE e.id<? AND (?='' OR e.status=?) AND instr(e.text,?)>0 AND (?='' OR e.kind=?)
      ORDER BY e.id DESC LIMIT ?""",
        (before or 9223372036854775807, status, status, query, kind, kind, limit + 1))
    items = rows[:limit]
    return {'items': attach_request_counts(items), 'next_before': items[-1]['id'] if len(rows) > limit else None}


def wake_cursor(before):
    if not before:
        return None, ''
    try:
        value = json.loads(before)
        if (isinstance(value, list) and len(value) == 2 and type(value[0]) in (int, float)
                and math.isfinite(value[0]) and isinstance(value[1], str)):
            return float(value[0]), value[1]
    except (ValueError, OverflowError):
        pass
    raise ValueError('分页游标无效')


def read_wakes(root, *args):
    # A historical text search can still inspect many traces. Keep that work
    # off the Agent event loop and do not share the writer across threads.
    uri = (root / 'sakubot.sqlite3').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        return _wake_page(db, *args)


def list_wakes(store, before, limit, status, query):
    return _wake_page(store.db, before, limit, status, query)


def _wake_page(db, before, limit, status, query):
    at, sort_key = wake_cursor(before)
    rows = []
    # Sort only lightweight keys. In particular never evaluate json_valid(trace)
    # or read the post-trace summary column for every historical run before LIMIT.
    while len(rows) <= limit:
        keys = db.execute("""SELECT * FROM (
            SELECT at, 'e:' || id AS k FROM events
            WHERE kind='wake' AND (?='' OR status=?)
              AND (?='' OR instr(text,?) OR instr(label,?) OR instr(target,?))
            UNION ALL
            SELECT started, 'r:' || id FROM runs WHERE event_id IS NULL AND (?='' OR status=?)
          ) WHERE (? IS NULL OR at<? OR (at=? AND k<?))
          ORDER BY at DESC, k DESC LIMIT ?""", (status, status, query, query, query, query,
            status, status, at, at, at, sort_key, limit + 1)).fetchall()
        if not keys:
            break
        events = [int(k[2:]) for _, k in keys if k.startswith('e:')]
        runs = [k[2:] for _, k in keys if k.startswith('r:')]
        batch = {}
        if events:
            ids = ','.join('?' for _ in events)
            for row in db.execute(f"""SELECT e.id, e.uid, e.at, e.kind, e.source, e.actor, e.label,
                    e.target, e.text, e.meta, e.status, e.priority, e.expires, e.error,
                    'e:' || e.id AS sort_key, {RUN_FIELDS}
                    FROM events e {RUN_JOIN} WHERE e.id IN ({ids})""", events):
                batch[row['sort_key']] = dict(row)
        if runs:
            ids = ','.join('?' for _ in runs)
            for row in db.execute(f"""SELECT 'agent:' || id AS id, 'agent:' || id AS uid,
                    started AS at, 'wake' AS kind, 'agent-instance' AS source, '' AS actor,
                    coalesce(json_extract(trace,'$.agent_profile.name'),json_extract(trace,'$.agent_id'),'Agent') AS label,
                    coalesce(json_extract(trace,'$.agent_id'),'') AS target,
                    coalesce(json_extract(trace,'$.wake_goal'),'') AS text, '{{}}' AS meta, status,
                    0 AS priority, 0 AS expires, error, 'r:' || id AS sort_key, id AS run_id,
                    coalesce(summary,'') AS summary
                    FROM runs WHERE id IN ({ids}) AND json_valid(trace)""", runs):
                if not query or any(query in str(row[field]) for field in ('text', 'label', 'target')):
                    batch[row['sort_key']] = dict(row)
        rows.extend(batch[key] for _, key in keys if key in batch)
        if len(keys) <= limit:
            break
        at, sort_key = keys[-1]
    items = rows[:limit]
    next_before = json.dumps([items[-1]['at'], items[-1]['sort_key']], separators=(',', ':')) if len(rows) > limit else None
    for row in items:
        row.pop('sort_key')
    return {'items': attach_request_counts(items), 'next_before': next_before}


def wake_detail(store, identifier, event_id=None):
    """Project one wake's recorded wire messages without returning the run trace."""
    run = store.one("""SELECT id,event_id,status,error,
        CASE WHEN json_valid(trace) THEN json_extract(trace,'$._sakubot_trace_v1') END AS packed,
        CASE WHEN json_valid(trace) THEN json_type(trace,'$.api_requests') END AS requests_type,
        CASE WHEN json_valid(trace) THEN coalesce(json_array_length(trace,'$.api_requests'),0)
          ELSE 0 END AS request_count
        FROM runs WHERE id=?""", (identifier,))
    if not run:
        return None
    if event_id is None:
        event_id = run['event_id']
    detail = {key: run[key] for key in ('id', 'status', 'error')}
    detail.update(step=None, request_state='unavailable', messages=[], injections=[])

    if run['packed']:
        row = store.one('SELECT detail FROM trace_wakes WHERE run_id=? AND event_id=?', (identifier, event_id))
        if not row:
            count = json.loads(run['packed'])['requests']
            if count == 0 or (count is None and run['status'] in ('pending', 'running', 'waiting')):
                detail['request_state'] = 'not_submitted'
            return detail
        detail.update(json.loads(zlib.decompress(row['detail'])))
        if not any(item['source']['kind'] == 'wake' for item in detail['messages']):
            detail['messages'], detail['injections'] = [], []
            return detail
        for item in detail['messages'] + detail['injections']:
            item['message'] = json.loads(read_object(store.db, bytes.fromhex(item.pop('digest'))))
        detail['request_state'] = 'recorded'
        return detail

    request = store.one("""SELECT CAST(request.key AS INTEGER) AS position,
          json_extract(request.value,'$.step') AS step
        FROM runs r, json_each(CASE WHEN json_valid(r.trace) THEN r.trace ELSE '{}' END,
          '$.api_requests') request
        WHERE r.id=? AND request.type='object' AND EXISTS (
          SELECT 1 FROM json_each(request.value,'$.message_sources') source
          WHERE source.type='object' AND json_extract(source.value,'$.kind')='wake'
            AND json_extract(source.value,'$.event_id') IS ?)
        ORDER BY CAST(request.key AS INTEGER) LIMIT 1""", (identifier, event_id))
    if not request:
        if not run['request_count'] and (run['requests_type'] == 'array' or run['status'] in ('pending', 'running', 'waiting')):
            detail['request_state'] = 'not_submitted'
        return detail

    path = '$.api_requests[' + str(request['position']) + ']'
    rows = store.rows("""WITH request AS MATERIALIZED (
          SELECT json_extract(trace,? || '.body.messages') AS messages,
            json_extract(trace,? || '.message_sources') AS sources,
            json_extract(trace,? || '.message_tails') AS tails
          FROM runs WHERE id=?)
        SELECT CAST(source.key AS INTEGER) AS position, source.value AS source,
          json_extract(request.messages,'$[' || source.key || ']') AS message,
          json_extract(request.tails,'$[' || source.key || ']') AS tail
        FROM request, json_each(request.sources) source
        WHERE source.type='object'
          AND json_type(request.messages,'$[' || source.key || ']')='object'
          AND (
            (json_extract(source.value,'$.kind') IN ('wake','wake_context','source_change')
              AND json_extract(source.value,'$.event_id') IS ?)
            OR (json_extract(source.value,'$.kind')='temporary'
              AND (json_extract(source.value,'$.event_id') IS NULL
                OR json_extract(source.value,'$.event_id') IS ?)))
        ORDER BY CAST(source.key AS INTEGER)""", (path, path, path, identifier, event_id, event_id))
    for row in rows:
        item = {'index': row['position'], 'message': json.loads(row['message']),
                'source': json.loads(row['source'])}
        if row['tail']:
            item['tail'] = json.loads(row['tail'])
        group = 'injections' if item['source']['kind'] == 'temporary' else 'messages'
        detail[group].append(item)
    detail['step'] = request['step']
    if any(item['source']['kind'] == 'wake' for item in detail['messages']):
        detail['request_state'] = 'recorded'
    else:
        detail['messages'], detail['injections'] = [], []
    return detail
