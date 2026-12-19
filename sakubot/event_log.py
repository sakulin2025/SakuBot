"""Read-only projections for the Event Center."""

import json
import math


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


def list_wakes(store, before, limit, status, query):
    at, sort_key = wake_cursor(before)
    rows = store.rows(f"""SELECT * FROM (
        SELECT e.id, e.uid, e.at, e.kind, e.source, e.actor, e.label, e.target, e.text, e.meta, e.status,
          e.priority, e.expires, e.error, 'e:' || e.id AS sort_key, {RUN_FIELDS}
        FROM events e {RUN_JOIN} WHERE e.kind='wake'
        UNION ALL
        SELECT 'agent:' || r.id AS id, 'agent:' || r.id AS uid, r.started AS at, 'wake' AS kind,
          'agent-instance' AS source, '' AS actor,
          coalesce(json_extract(r.trace,'$.agent_profile.name'), json_extract(r.trace,'$.agent_id'), 'Agent') AS label,
          coalesce(json_extract(r.trace,'$.agent_id'),'') AS target,
          coalesce(json_extract(r.trace,'$.wake_goal'),'') AS text, '{{}}' AS meta, r.status,
          0 AS priority, 0 AS expires, r.error, 'r:' || r.id AS sort_key, r.id AS run_id,
          coalesce(r.summary,'') AS summary
        FROM runs r WHERE r.event_id IS NULL AND json_valid(r.trace)
      ) WHERE (?='' OR status=?) AND (instr(text,?)>0 OR instr(label,?)>0 OR instr(target,?)>0)
        AND (? IS NULL OR at<? OR (at=? AND sort_key<?))
      ORDER BY at DESC, sort_key DESC LIMIT ?""", (status, status, query, query, query, at, at, at, sort_key, limit + 1))
    items = rows[:limit]
    next_before = json.dumps([items[-1]['at'], items[-1]['sort_key']], separators=(',', ':')) if len(rows) > limit else None
    for row in items:
        row.pop('sort_key')
    return {'items': attach_request_counts(items), 'next_before': next_before}


def wake_detail(store, identifier, event_id=None):
    """Project one wake's recorded wire messages without returning the run trace."""
    run = store.one("""SELECT id,event_id,status,error,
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
