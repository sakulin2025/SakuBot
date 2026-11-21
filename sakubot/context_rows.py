"""Model message provenance and persistence policy. Underscored fields stay local."""

from .injections import injection


def context_row(message, kind, *, scope='turn', persist=True, source='', event_id=None):
    context = {'kind': kind, 'scope': scope, 'persist': persist}
    if source:
        context['source'] = source
    if event_id is not None:
        context['event_id'] = event_id
    return {**message, '_context': context}


def is_persistent(row):
    context = row.get('_context')
    return context['persist'] if context else not row.get('_temporary')


def describe(row):
    context = row.get('_context')
    if context:
        return context
    if row.get('_summary'):
        return {'kind': 'summary'}
    if row.get('_history_position') or row.get('_event_id') or row.get('_history'):
        return {'kind': 'history', **({'event_id': row['_event_id']} if row.get('_event_id') else {})}
    if row.get('_source_notice'):
        return {'kind': 'source_change'}
    if row.get('_active_task'):
        return {'kind': 'wake'}
    if row.get('_temporary'):
        return {'kind': 'temporary'}
    role = row.get('role', '')
    return {'kind': role if role in ('system', 'tool', 'assistant') else 'history'}


def transient_row(row, *, scope='turn'):
    data = row.get('_injection', {})
    return context_row(row, 'temporary', scope=scope, persist=False, source=data.get('source', ''))


def requirement(content, source, heading='本轮任务要求', *, event_id=None):
    row = injection(content, source=source, category='requirement', role='user')
    return context_row({**row, 'content': '【' + heading + '】\n' + content},
                       'temporary', persist=False, source=source, event_id=event_id)
