"""Convert processed QQ records to readable, model-facing text."""

from datetime import datetime
from zoneinfo import ZoneInfo

from sakubot.prompt_text import fields, line
from sakubot.message_tail import section


ZONE = ZoneInfo('Asia/Shanghai')
GROUP_ROLES = {'owner': '群主', 'admin': '群管理员', 'member': '群成员'}


def sender_display(message):
    name = line(message.get('sender_name') or '')
    if not name or name == str(message.get('sender_id', '')):
        name = '未取得名称的发送者'
    badges = []
    if message.get('is_owner'):
        badges.append('主人')
    if message.get('is_self'):
        badges.append('机器人')
    role = GROUP_ROLES.get(message.get('sender_role')) if str(message.get('session_id', '')).lower().startswith('group:') else None
    if role:
        badges.append(role)
    return name[:120] + ('（' + '、'.join(badges) + '）' if badges else '')


def message_text(message):
    parts = message.get('parts')
    if not parts:
        return str(message.get('text') or '')[:100000]
    return ''.join('[回复消息]' if part.get('type') == 'reply' else str(part.get('text') or '')
                   for part in parts)[:100000]


def conversation_details(message, *, external=False):
    group = str(message['session_id']).lower().startswith('group:')
    return fields([
        ('会话', 'QQ ' + ('外部' if external else '') + ('群聊' if group else '私聊')),
        ('发送者', sender_display(message)),
    ])


def conversation_tail(message, *, external=False):
    group = str(message['session_id']).lower().startswith('group:')
    return [section('source', [
        ('session', '会话', 'QQ ' + ('外部' if external else '') + ('群聊' if group else '私聊')),
        ('sender', '发送者', sender_display(message)),
    ], source='qq', identities={'session': str(message['session_id']).lower(),
                                'sender': message['sender_id']})]


def format_messages(messages):
    rows = []
    remaining = 12000
    for message in reversed(messages):
        at = message.get('sent_at') or message.get('at')
        try:
            when = datetime.fromtimestamp(at, ZONE).strftime('%Y-%m-%d %H:%M:%S（北京时间）')
        except (TypeError, ValueError, OverflowError, OSError):
            when = ''
        heading = ('[' + when + '] ' if when else '') + sender_display(message)
        body = message_text(message).strip() or '[无文字正文]'
        record = fields([(heading, body)])
        if len(record) > remaining:
            if not rows:
                rows.append(record[:remaining - 1] + '…')
            rows.append('较早或过长的消息已省略。')
            break
        rows.append(record)
        remaining -= len(record) + 2
    return '\n\n'.join(reversed(rows)) or '无消息'
