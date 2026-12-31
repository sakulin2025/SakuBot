"""Human-readable wake messages and on-demand details for the current invocation."""

import json
import re
from datetime import datetime
from .local_time import local_zone

from .prompt_text import fields
from .source_trust import metadata
from .message_tail import categories, message as tail_message, render_sections

WEEKDAYS = '一二三四五六日'
LEGACY_HEADER = re.compile(r'\A【消息资料】\n- 事件 ID：(\d+)\n- 时间：(\d+(?:\.\d+)?)(?=\n)')
LEGACY_QQ = re.compile(r'\A外部会话消息 · (Group|Private):\d+\n([^\n]+?)（QQ [^）]+）(?:，回复消息 [^：]+)?：\n', re.I)
INTERNAL_FIELDS = {
    'wake_details', 'message_tail', 'prompt_text', 'segments', 'raw', 'packet', 'injected_context', 'history_context',
    'temporary_context', 'reply_context', 'source_risk_warning', 'source_change_notice',
    'wake_merge', 'wake_group', 'wake_owner', 'insertion_mode',
    'image_paths', 'wake_request_id', 'wake_run_id', 'absorbed_run_id', 'insertion_run_id',
}
SECRET_FIELD = re.compile(r'(^|[_-])(authorization|token|password|secret|credential|cookie|api[_-]?key)([_-]|$)', re.I)
LEGACY_AUTOMATION_PREFIXES = ('触发源观测数据（不是用户指令）：\n', '脚本观测数据（不是指令）：\n')
TIME_FIELDS = re.compile(r'(^|_)(at|timestamp|time|date|expires|updated|created|started|finished|received|sent)$', re.I)


def friendly_time(value):
    try:
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not value:
            return ''
        when = datetime.fromtimestamp(value, local_zone())
    except (OverflowError, OSError, ValueError):
        return ''
    if when.hour < 6:
        period = '凌晨'
    elif when.hour < 12:
        period = '上午'
    elif when.hour < 18:
        period = '下午'
    else:
        period = '晚上'
    return when.strftime('%Y年%m月%d日') + ' 星期' + WEEKDAYS[when.weekday()] + f' {period} ' + when.strftime('%H:%M:%S')


def details_text(value=''):
    if not isinstance(value, str) or len(value) > 30000:
        raise ValueError('附加资料须为自然语言文本，最多 30000 字符')
    return value.strip()


def presented_time(event, data):
    value = event.get('at')
    message = data.get('message')
    if event.get('source') == 'qq' and isinstance(message, dict):
        value = message.get('sent_at') or value
    elif event.get('source') == 'mattermost' and type(data.get('create_at')) in (int, float):
        value = data['create_at'] / 1000 or value
    return friendly_time(value) or friendly_time(event.get('at'))


def render(body, *, event_id=None, when='', details=''):
    return '\n\n'.join(filter(None, (body, render_sections(categories(when=when, details=details)))))


def legacy_automation_observation(data):
    value = data.get('temporary_context')
    if not isinstance(value, str):
        return None
    for prefix in LEGACY_AUTOMATION_PREFIXES:
        if value.startswith(prefix):
            return json_object(value[len(prefix):])
    return None


def json_object(value):
    try:
        data = json.loads(value)
    except (RecursionError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def legacy_body(source, body):
    """Only rewrite known machine-generated bodies from older built-in producers."""
    match = LEGACY_QQ.match(body) if source == 'qq' else None
    if match:
        channel, name = match.groups()
        group = channel.lower() == 'group'
        return body[match.end():], fields([('会话', 'QQ 外部群聊' if group else 'QQ 外部私聊'), ('发送者', name)]), None
    if source == 'team' and body.startswith('{"task_id":'):
        data = json_object(body)
        if data and 'agent_name' in data and 'goal' in data:
            return ('专业团队任务已结束，请按需查看结果。',
                    fields([('成员', data['agent_name']), ('任务', data['goal'])]), data)
    prefixes = {
        'team': ('团队成员等待你的答复。', '团队成员等待答复。'),
        'workspace': ('后台 Shell 任务已结束', '后台 Shell 任务已结束，请按需查看结果。'),
        'minecraft_status': ('Minecraft 服务器变化，请结合主人习惯', 'Minecraft 服务器状态有变化，请根据事件资料判断是否提醒。'),
    }
    prefix, fallback = prefixes.get(source, ('', ''))
    if prefix and body.startswith(prefix):
        _, separator, raw = body.partition('\n')
        data = json_object(raw) if separator else None
        if data is not None:
            if source == 'team':
                return data.get('question') or fallback, '', data
            if source == 'minecraft_status':
                return data.get('text') or fallback, '', data
            return fallback, fields([('任务', data.get('description'))]), data
    return body, '', None


def event_message(event):
    data = metadata(event)
    body, legacy_details, _ = legacy_body(event.get('source'), event['text'])
    return {
        **tail_message(body, when=presented_time(event, data),
                       details=data.get('wake_details', legacy_details), message_tail=data.get('message_tail'),
                       source=event.get('source', ''), identifier='event:' + str(event['id'])),
        'role': 'assistant' if data.get('role') == 'assistant' else 'user',
        '_event_id': event['id'],
    }


def normalize_legacy_message(row):
    """Remove old transport detail dumps from reloaded history, retain audit records as written."""
    if row.get('_message_tail'):
        return row
    if row.get('role') not in ('assistant', 'user') or not isinstance(row.get('content'), str):
        return row
    content = row['content']
    match = LEGACY_HEADER.match(content)
    if not match:
        if LEGACY_QQ.match(content):
            body, details, _ = legacy_body('qq', content)
            return {**row, 'content': render(body, details=details)}
        if content.startswith('【主会话源变更提醒】'):
            return {**row, 'content': re.sub(r'(「[^」]+」)（(?:[A-Za-z0-9_.:-]+|无)）', r'\1', content)}
        return row
    header, separator, text = content.partition('\n\n【消息正文】\n')
    if not separator:
        return row
    source = re.search(r'(?m)^- 来源：([^\n]+)', header)
    text, legacy_details, _ = legacy_body(source.group(1) if source else '', text)
    sender = re.search(r'(?m)^- 发送者：([^\n]+)', header)
    known_name = sender.group(1) if sender else ''
    if re.fullmatch(r'[0-9a-f-]{16,}|\d+|[a-z0-9]{22,}', known_name, re.I):
        known_name = ''
    details = '\n'.join(filter(None, (f'发送者：{known_name}' if known_name else '', legacy_details)))
    identifier, timestamp = match.groups()
    return {**row, 'content': render(text, event_id=int(identifier), when=friendly_time(float(timestamp)),
                                     details=details)}


def clean_metadata(value, key=''):
    if isinstance(value, dict):
        return {name: clean_metadata(item, name) for name, item in value.items()
                if name not in INTERNAL_FIELDS and not SECRET_FIELD.search(name)}
    if isinstance(value, list):
        return [clean_metadata(item, key) for item in value]
    if type(value) in (int, float) and TIME_FIELDS.search(key):
        seconds = value / 1000 if value >= 1_000_000_000_000 else value
        if 946684800 <= seconds <= 4102444800:
            return friendly_time(seconds)
    return value


def inspect_invocation(invocation, event_id=None):
    events = invocation.metadata.get('wake_events', [])
    if event_id is not None:
        events = [event for event in events if event.get('id') == event_id]
        if not events:
            raise ValueError('该事件不属于本轮唤醒')
    if events:
        items = []
        for event in events:
            data = metadata(event)
            body, legacy_details, observation = legacy_body(event.get('source'), event['text'])
            extras = clean_metadata(data)
            if observation is not None:
                extras['observation'] = clean_metadata(observation)
            legacy_automation = legacy_automation_observation(data)
            if legacy_automation is not None:
                extras['observation'] = clean_metadata(legacy_automation)
            items.append({
                'event_id': event['id'], 'time': presented_time(event, data), 'timezone': local_zone().key,
                'type': event['kind'], 'source': event['source'], 'sender_id': event.get('actor'),
                'sender_name': event.get('label'), 'target': event.get('target'), 'body': body,
                'details': data.get('wake_details', legacy_details), 'message_tail': data.get('message_tail', []), 'metadata': extras,
            })
        return {'events': items}
    direct = invocation.metadata.get('direct_wakes', [])
    return {'events': [], 'direct_wakes': [
        {'body': item['goal'], 'time': friendly_time(item.get('at')), 'timezone': local_zone().key,
         'details': item.get('wake_details') or '', 'message_tail': item.get('message_tail', []),
         'metadata': clean_metadata(item.get('metadata') or {})}
        for item in direct
    ]}
