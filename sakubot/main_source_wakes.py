"""Identify genuine main-conversation inputs prepared for the model."""

from .source_trust import metadata, trusted_input


def contacts(runtime, invocation, batch):
    seen = invocation.metadata.setdefault('_main_source_contacts', set())
    result = []
    for event in batch:
        if event['id'] in seen or event['kind'] != 'wake' or event['target'] != 'main':
            continue
        data = metadata(event)
        if data.get('retry_from_run') or data.get('retry_of') or data.get('retry_event_id'):
            continue
        source = data.get('conversation_source')
        if (event['source'] == 'web-chat' and event['uid'].startswith('web-chat:')
                and event['actor'] == 'owner' and data.get('channel') == 'web'):
            source = 'web-chat'
        elif not (isinstance(source, str) and source.startswith(event['source'] + '.')
                  and event['uid'].startswith('main-source:' + source + ':')
                  and data.get('role') == 'user'):
            continue

        seen.add(event['id'])
        result.append({'id': event['id'], 'source_id': source,
                       'trusted': trusted_input(runtime, event),
                       'at': event['at'], 'text': event['text']})
    return result
