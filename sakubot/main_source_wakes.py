"""Identify genuine main-conversation inputs prepared for the model."""

from .conversation import is_builtin_web_source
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
        owner = False
        if (event['source'] == 'web-chat' and event['uid'].startswith('web-chat:')
                and event['actor'] == 'owner' and data.get('channel') == 'web'):
            source = 'web-chat'
            owner = True
        elif not (isinstance(source, str) and source.startswith(event['source'] + '.')
                  and event['uid'].startswith('main-source:' + source + ':')
                  and data.get('role') == 'user'):
            continue
        elif (is_builtin_web_source(source) and event['source'] == 'messaging'
              and event['actor'] == 'owner' and data.get('channel') == 'web'):
            owner = True

        if event['source'] == 'qq' and isinstance(data.get('message'), dict):
            owner = data['message'].get('is_owner') is True
        trusted = trusted_input(runtime, event)
        seen.add(event['id'])
        result.append({'id': event['id'], 'source_id': source,
                       'trusted': trusted, 'is_owner': trusted and owner,
                       'at': event['at'], 'text': event['text']})
    return result
