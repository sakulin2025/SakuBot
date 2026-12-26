"""Structured message trailers, adjacent-message deltas and immutable send records."""
import copy
import re
import uuid
from html import escape

from .context_rows import context_row


def section(name, items, *, source='', identities=None):
    """Build a category from (stable key, display label, text value) triples."""
    identities = identities or {}
    return {'name': name, 'source': source, 'fields': [
        {'key': key, 'label': label, 'value': value,
         **({'identity': str(identities[key])} if key in identities else {})}
        for key, label, value in items]}


def normalize(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError('message_tail 须为分类列表')
    result, names = [], set()
    for category in value:
        if not isinstance(category, dict):
            raise ValueError('尾随分类须为对象')
        name = category.get('name')
        if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name) or name in names:
            raise ValueError('尾随分类名须为不重复的小写字母、数字和下划线，以字母开头')
        names.add(name)
        fields, keys = category.get('fields'), set()
        if not isinstance(fields, list) or not isinstance(category.get('source', ''), str):
            raise ValueError('尾随分类须包含 fields 列表，source 须为文本')
        entries = []
        for field in fields:
            if not isinstance(field, dict):
                raise ValueError('尾随字段须为对象')
            key, label, text = field.get('key'), field.get('label'), field.get('value')
            if not isinstance(key, str) or not key or key in keys or (name == 'info' and key in ('time', 'workspace')):
                raise ValueError('尾随字段键须非空且不重复，info.time 和 info.workspace 由框架生成')
            keys.add(key)
            if not isinstance(label, str) or not label.strip() or '\n' in label or '\r' in label:
                raise ValueError('尾随字段 label 须为单行非空文本')
            if text is None or text == '':
                continue
            if not isinstance(text, str) or not isinstance(field.get('identity', ''), str):
                raise ValueError('尾随字段 value 和 identity 须为文本')
            entries.append({'key': key, 'label': label.strip(), 'value': text,
                            **({'identity': field['identity']} if 'identity' in field else {})})
        result.append({'name': name, 'source': category.get('source', ''), 'fields': entries})
    return result


def categories(*, when='', details='', message_tail=None, source=''):
    supplied = normalize(message_tail)
    by_name = {item['name']: item for item in supplied}
    info = by_name.pop('info', {'name': 'info', 'source': 'framework', 'fields': []})
    info['source'] = 'framework' if not info['fields'] else 'framework / ' + (info['source'] or source)
    if when:
        info['fields'].insert(0, {'key': 'time', 'label': '时间', 'value': when})
    origin = by_name.pop('source', {'name': 'source', 'source': source, 'fields': []})
    if details:
        if any(field['key'] == 'details' for field in origin['fields']):
            raise ValueError('wake_details 与 source.details 不能重复提供')
        origin['fields'].append({'key': 'details', 'label': '资料', 'value': details})
    result = [info, origin, *by_name.values()]
    for item in result:
        item['source'] = item['source'] or source
    return result


def render_sections(items):
    return '\n\n'.join(
        '<' + item['name'] + '>\n' + '\n'.join(
            '- ' + escape(field['label'], quote=False) + '：' + escape(field['value'], quote=False)
            for field in item['fields']) + '\n</' + item['name'] + '>'
        for item in items if item['fields'])


def message(body, *, when='', details='', message_tail=None, source='', identifier=None):
    items = categories(when=when, details=details, message_tail=message_tail, source=source)
    return {'role': 'user', 'content': '\n\n'.join(filter(None, (body, render_sections(items)))),
            '_message_tail': {'id': identifier or uuid.uuid4().hex, 'body': body,
                              'categories': items, 'frozen': False}}


def fingerprint(field):
    return field['label'], field['value'], field.get('identity', '')


def decide(current, previous):
    before = {item['name']: item for item in previous['categories']} if previous else {}
    result = []
    for item in current['categories']:
        old = {field['key']: field for field in before.get(item['name'], {}).get('fields', [])}
        fields = []
        for field in item['fields']:
            prior = old.pop(field['key'], None)
            if item['name'] == 'info' and field['key'] == 'workspace':
                fields.append({**field, 'status': 'sent', 'reason': 'always'})
                continue
            same = prior is not None and fingerprint(field) == fingerprint(prior)
            fields.append({**field, 'status': 'unchanged' if same else 'sent',
                           'reason': 'unchanged' if same else ('changed' if prior else 'added')})
        fields.extend({**field, 'value': None, 'status': 'missing', 'reason': 'missing'} for field in old.values())
        present = [field for field in fields if field['status'] != 'missing']
        sent = sum(field['status'] == 'sent' for field in present)
        status = ('missing' if not present else 'sent' if sent == len(present)
                  else 'partial' if sent else 'unchanged')
        result.append({**item, 'fields': fields, 'status': status,
                       'reason': 'missing' if any(field['status'] == 'missing' for field in fields) else status})
        before.pop(item['name'], None)
    result.extend({**item, 'status': 'missing', 'fields': [
        {**field, 'value': None, 'status': 'missing', 'reason': 'missing'} for field in item['fields']]}
        for item in before.values())
    return {'baseline': previous['id'] if previous else None, 'categories': result}


def prepare(messages, *, workspace=None):
    """Finalize unsent rows in admission order; restore anchors lost to compression."""
    previous, last_row, known = None, None, {}
    for row in messages:
        for item in row.get('_message_tail_restore', []):
            for field in item['fields']:
                known[item['name'], field['key']] = fingerprint(field)
        tail = row.get('_message_tail')
        if not tail:
            # Old user records have no reliable full snapshot. Do not compare
            # across such a business-message boundary using a more distant row.
            if (row.get('role') == 'user' and row.get('_history_position')
                    and not row.get('_source_notice') and not row.get('_summary')
                    and not row.get('_message_tail_restore')):
                previous, known = None, {}
            continue
        if not tail['frozen']:
            info = next(item for item in tail['categories'] if item['name'] == 'info')
            fields = [field for field in info['fields'] if field['key'] != 'workspace']
            if workspace:
                index = 1 if fields and fields[0]['key'] == 'time' else 0
                fields.insert(index, {'key': 'workspace', 'label': '工作空间', 'value': workspace})
            info['fields'] = fields
            tail['decision'] = decide(tail, previous)
            sent = [{**item, 'fields': [field for field in item['fields'] if field['status'] == 'sent']}
                    for item in tail['decision']['categories']]
            row['content'] = '\n\n'.join(filter(None, (tail['body'], render_sections(sent))))
        for item in tail['decision']['categories']:
            for field in item['fields']:
                if field['status'] == 'sent':
                    known[item['name'], field['key']] = fingerprint(field)
        previous, last_row = tail, row
    if previous and any(known.get((item['name'], field['key'])) != fingerprint(field)
                        for item in previous['categories'] for field in item['fields']):
        items = copy.deepcopy(previous['categories'])
        restored = context_row({'role': 'user', 'content': render_sections(items),
                                '_message_tail_restore': items}, 'wake_context',
                               source='framework.message_tail', event_id=last_row.get('_event_id'))
        messages.append(restored)


def freeze(messages):
    """Called only when the provider wire request is captured."""
    changed_positions = set()
    for row in messages:
        tail = row.get('_message_tail')
        if tail and not tail['frozen']:
            tail['frozen'] = True
            if row.get('_history_position'):
                changed_positions.add(row['_history_position'])
    return changed_positions


def describe(row):
    tail = row.get('_message_tail')
    if tail and tail.get('decision'):
        return copy.deepcopy(tail['decision'])
    if row.get('_message_tail_restore'):
        return {'baseline': None, 'restored': True, 'categories': [
            {**copy.deepcopy(item), 'status': 'sent' if item['fields'] else 'missing',
             'fields': [{**copy.deepcopy(field), 'status': 'sent', 'reason': 'restored'}
                        for field in item['fields']]}
            for item in row['_message_tail_restore']]}
    return None
