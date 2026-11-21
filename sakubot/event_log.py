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
