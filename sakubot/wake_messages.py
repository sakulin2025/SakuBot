"""The event's contribution to both live prompts and recovered turns."""

from .context_rows import context_row, requirement
from .wake_content import event_message, legacy_automation_observation
from .wake_routing import metadata, notice_entry


def event_rows(event, *, source_change_enabled):
    data = metadata(event)
    source, identifier = event['source'], event['id']
    rows = []
    notice = notice_entry(data.get('source_change_notice'), event_id=identifier) if source_change_enabled else None
    if notice:
        rows.append(notice)
    for key in ('history_context', 'injected_context'):
        for item in data.get(key) or []:
            if isinstance(item, dict) and item.get('role') in ('user', 'assistant') and isinstance(item.get('content'), str):
                rows.append(context_row({'role': item['role'], 'content': item['content']},
                                        'wake_context', persist=not item.get('_temporary'),
                                        source=item.get('owner') or source, event_id=identifier))
    temporary = data.get('temporary_context')
    if isinstance(temporary, str) and temporary and legacy_automation_observation(data) is None:
        rows.append(requirement(temporary, source, f'关联事件 {identifier} 的本轮任务要求', event_id=identifier))
    if data.get('source_risk_warning'):
        rows.append(context_row({'role': 'user', 'content': data['source_risk_warning']}, 'temporary',
                                persist=False, source='framework.source_trust', event_id=identifier))
    rows.append(context_row(event_message(event), 'wake', source=source, event_id=identifier))
    return rows
