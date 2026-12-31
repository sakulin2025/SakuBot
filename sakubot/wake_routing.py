"""Main-wake source identity, contiguous insertion and source-change notices."""
import json
import time

from .context_rows import context_row
from .conversation import is_builtin_web_source


def metadata(event):
    value = event.get('meta') or {}
    return json.loads(value) if isinstance(value, str) else value


def identity(event):
    data = metadata(event)
    if isinstance(data.get('conversation_source'), str) and data['conversation_source']:
        return 'conversation:' + data['conversation_source']
    restored = resume_source(event, data)
    if restored:
        return 'conversation:' + restored
    if event.get('source') == 'web-chat':
        return 'web-chat'
    return 'event:' + str(event.get('source', '')) + ':' + str(event.get('target', 'main'))


def resume_source(event, data):
    if (event.get('source') == 'system_control'
            and (data.get('startup_wake') is True or data.get('resumed_after_restart') is True)):
        saved = data.get('resume_conversation_source')
        return saved if isinstance(saved, str) else ''
    return None


def insertion_metadata(runtime, source, target, data, insertion):
    if target != 'main' or insertion == 'queue':
        return {}
    active = runtime.current_run
    active = active if active and active.get('kind') != 'compression' else None
    if insertion == 'same_source_boundary':
        if not active:
            return {}
        # Different-source requests remain pending. A deliberate source switch
        # can make them eligible at the next boundary of this same run.
    result = {'insertion_mode': insertion}
    if active:
        result['insertion_run_id'] = active['id']
    return result


def absorbable_wakes(runtime, invocation):
    current = runtime.current_run
    if ((isinstance(current, dict) and current.get('_temporary_wake') is True)
            or isinstance(invocation.metadata.get('_temporary_wake'), dict)):
        return []
    now = time.time()
    rows = runtime.store.rows("SELECT * FROM events WHERE kind='wake' AND status='pending' AND (expires=0 OR expires>?) ORDER BY id", (now,))
    active_events = invocation.metadata.get('wake_events', [])
    active_source = (runtime.current_run or {}).get('wake_source') or (identity(active_events[-1]) if active_events else '')
    # Never absorb another socket's work after disconnect/reconnect.
    owner = next((metadata(e).get('endpoint_channel') for e in active_events
                  if metadata(e).get('endpoint_channel')), None)
    def compatible(row):
        channel = metadata(row).get('endpoint_channel')
        return not channel or owner is None or channel == owner

    settings = runtime.config.settings.conversation
    if settings.wake_insertion == 'same_source_boundary' and settings.same_source_priority and active_source:
        # Only requests explicitly eligible for this active run may bypass other
        # sources. Ordinary queued requests and stale run insertions stay queued.
        return [row for row in rows if row['target'] == 'main'
            and not metadata(row).get('retry_from_run')
            and metadata(row).get('temporary_wake') is not True
            and metadata(row).get('insertion_mode') == 'same_source_boundary'
            and metadata(row).get('insertion_run_id') == invocation.run_id
            and identity(row) == active_source and compatible(row)]
    batch_source = None
    result = []
    for row in rows:
        data = metadata(row)
        if not compatible(row):
            break
        owner = owner or data.get('endpoint_channel')
        mode = data.get('insertion_mode')
        if (row['target'] != 'main' or data.get('retry_from_run') or data.get('temporary_wake') is True
                or (mode not in ('next_boundary', 'same_source_boundary') and not data.get('insertion_run_id'))):
            break
        source = identity(row)
        if mode == 'same_source_boundary' and (source != active_source or data.get('insertion_run_id') != invocation.run_id):
            break
        if batch_source is not None and source != batch_source:
            break
        batch_source = source
        result.append(row)
    return result


def change_source(runtime, key, invocation, *, explicit=False, restoring=False, announce=True, event_id=None):
    """Switch routing immediately and compare this wake with the last wake source."""
    from .wake_prompt import CHANGE_DEFAULT, context, render
    conversation = runtime.conversation
    if not restoring and key not in conversation.sources:
        raise ValueError('对话源未声明，请先调用 message_sources 获取有效 ID')
    previous = conversation.last_wake_source(exclude_event=event_id)
    current = conversation.current_source()
    routing_changed = key != current
    if explicit or routing_changed:
        from .reply_location import clear
        clear(runtime, invocation, key)
    if routing_changed:
        if explicit:
            invocation.metadata['_manual_source_change'] = True
            if runtime.current_run and runtime.current_run.get('id') == invocation.run_id:
                runtime.current_run['_manual_source_change'] = True
        conversation.select(key, restoring=restoring)
        if runtime.current_run and runtime.current_run['id'] == invocation.run_id:
            runtime.current_run['wake_source'] = 'conversation:' + key
    settings = runtime.config.settings.conversation
    notice = None
    if announce and key != previous and settings.source_change_enabled and not conversation.is_fallback(key):
        catalog = {item['id']: item for item in conversation.catalog()['items']}
        def descriptor(identifier):
            item = catalog.get(identifier, {})
            return {'id': identifier, 'name': item.get('name') or ('未就绪的会话源' if identifier else '未选择'), 'available': item.get('available', False), 'trusted': item.get('trusted', False)}
        variables = context(runtime, invocation)
        variables.update(previous_source=descriptor(previous), current_source=descriptor(key))
        try:
            rendered = render(settings.source_change_template, variables, source_change=True)
        except ValueError as exc:
            runtime.store.log('warning', 'conversation', 'source_change.template.failed', run_id=invocation.run_id, data={'error': str(exc)[:500]})
            rendered = render(CHANGE_DEFAULT, variables, source_change=True)
        notice = {'text': rendered, 'mode': settings.source_change_mode, 'previous': previous, 'current': key}
    if routing_changed:
        runtime.store.log('info', 'conversation', 'source.changed', run_id=invocation.run_id,
            data={'event_id': invocation.metadata.get('_main_event_id'), 'previous': current, 'current': key})
    return routing_changed, notice


def notice_entry(notice, *, event_id=None):
    if not notice or not notice.get('text'):
        return None
    return context_row({'role': 'user', 'content': '【主会话源变更提醒】\n' + notice['text'],
                        '_source_notice': True}, 'source_change', persist=notice.get('mode') != 'temporary',
                       source='conversation.source_change', event_id=event_id)


def is_source_notice(row):
    content = row.get('content')
    return row.get('_source_notice') is True or (
        row.get('role') == 'user' and isinstance(content, str)
        and content.startswith('【主会话源变更提醒】\n') and '\n\n【消息资料】\n' not in content
    )


def flush_source_notices(invocation, messages):
    for notice in invocation.metadata.pop('_pending_source_notices', []):
        entry = notice_entry(notice)
        if entry:
            messages.append(entry)


def begin_temporary(runtime, event, invocation):
    """Snapshot the route that a temporary conversation-source wake must restore."""
    data = metadata(event)
    if data.get('temporary_wake') is not True:
        return False
    if isinstance(invocation.metadata.get('_temporary_wake'), dict):
        return True
    conversation = runtime.conversation
    target = data.get('conversation_source', '')
    invocation.metadata['_temporary_wake'] = {
        'return_source': conversation.current_source(),
        'last_wake_source': conversation.last_wake_source(exclude_event=event['id']),
        'target': target if isinstance(target, str) else '',
    }
    current = runtime.current_run
    if isinstance(current, dict) and current.get('id') == invocation.run_id:
        current['_temporary_wake'] = True
    return True


def restore_temporary(runtime, invocation):
    """Silently restore the wake baseline and, unless switched manually, the response source."""
    state = invocation.metadata.get('_temporary_wake')
    if not isinstance(state, dict):
        return False
    conversation = runtime.conversation
    current = runtime.current_run
    manual = (invocation.metadata.get('_manual_source_change') is True
              or (isinstance(current, dict) and current.get('id') == invocation.run_id
                  and current.get('_manual_source_change') is True))
    identifier = state.get('return_source', '')
    if current and current.get('_endpoint_return') and 'messaging.endpoint' in conversation.sources:
        identifier = 'messaging.endpoint'
    if not isinstance(identifier, str):
        identifier = ''
    if identifier and identifier not in conversation.sources:
        identifier = ''
    if not manual:
        # Queued packets still own the temporary cell. Restore into a fresh one.
        position = {'source_id': identifier, 'context': {}}
        invocation.metadata['_reply_location'] = position
        if current and current.get('id') == invocation.run_id:
            current['_reply_location'] = position
        conversation.select(identifier, restoring=True, touch=False)
    baseline = state.get('last_wake_source', '')
    runtime.store.kv_set(conversation.LAST_WAKE_SOURCE_KEY, baseline if isinstance(baseline, str) else '')
    runtime.store.log('info', 'conversation', 'source.temporary.restored', run_id=invocation.run_id,
        data={'previous': state.get('target', ''), 'current': conversation.current_source(),
              'restored_source': not manual})
    return not manual


def activate(runtime, event, invocation):
    """Called only when a wake starts or is claimed at a safe boundary."""
    from .source_trust import attach_warning
    data = metadata(event)
    saved = resume_source(event, data)
    restoring = saved is not None
    key = saved if restoring else data.get('conversation_source', '')
    if not restoring and data.get('temporary_wake') is True:
        begin_temporary(runtime, event, invocation)
    if restoring or (isinstance(key, str) and key and key in runtime.conversation.sources):
        announce = not (not restoring and data.get('temporary_wake') is True
                        and is_builtin_web_source(key))
        _, notice = change_source(runtime, key, invocation, restoring=restoring, announce=announce, event_id=event["id"])
        if notice:
            data['source_change_notice'] = notice
            runtime.store.execute('UPDATE events SET meta=? WHERE id=?', (json.dumps(data, ensure_ascii=False), event['id']))
            event = {**event, 'meta': json.dumps(data, ensure_ascii=False)}
        if isinstance(key, str) and key and key in runtime.conversation.sources:
            runtime.conversation.set_last_wake_source(key)
    from .reply_location import follow
    follow(runtime, invocation, event)
    event = attach_warning(runtime, event, invocation)
    if runtime.current_run and runtime.current_run['id'] == invocation.run_id:
        runtime.current_run['wake_source'] = identity(event)
        if key == 'messaging.endpoint':
            runtime.conversation.endpoint.bind(invocation.run_id, data)
            runtime.current_run.setdefault('_endpoint_events', []).append(event['id'])
    return event
