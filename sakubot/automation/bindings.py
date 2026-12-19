"""Shared binding versions and transaction-safe changes scoped to one event source."""
import hashlib
import json
import time
from fnmatch import fnmatchcase

from sakubot.plugin import object_schema, text
from sakubot.store import encode


def version(binding):
    fields = {key: value for key, value in binding.items() if key not in ('version', 'updated')}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def check_version(binding, expected):
    if not binding or expected != version(binding):
        raise ValueError('绑定已变化或未提供 expected_version，请重新读取后编辑')


def describe(scripts, source, rows=None):
    rows = scripts.bindings() if rows is None else rows
    own = [row for row in rows if row['source'] == source]
    inherited = [row for row in rows if row['source'] != source and '*' in row['source'] and fnmatchcase(source, row['source'])]
    return {'bindings': own, 'wildcard_bindings': inherited, 'binding_count': len(own)}


def prepare(scripts, source, changes):
    if changes is None:
        return []
    if not isinstance(changes, list):
        raise ValueError('bindings 须为变更数组')
    result, seen = [], set()
    for change in changes:
        if not isinstance(change, dict) or change.get('action', 'save') not in ('save', 'delete'):
            raise ValueError('绑定变更 action 须为 save/delete')
        key = change.get('id')
        if key:
            if key in seen:
                raise ValueError('一次保存不可重复修改同一绑定')
            seen.add(key)
            row = scripts.runtime.store.one('SELECT data FROM automation_bindings WHERE id=?', (key,))
            old = json.loads(row['data']) if row else None
            if not old or old['source'] != source:
                raise ValueError('绑定不属于当前事件源，请重新读取')
            check_version(old, change.get('expected_version'))
        if change.get('action') == 'delete':
            if not key:
                raise ValueError('解绑须提供绑定 ID')
            result.append(('delete', key))
        else:
            data = {k: v for k, v in change.items() if k != 'action'}
            data['source'] = source
            result.append(('save', scripts.prepare_binding(data, require_version=True)))
    return result


def apply(db, changes):
    """Caller owns the transaction. Never commit or schedule work here."""
    for action, value in changes:
        if action == 'save':
            db.execute('INSERT OR REPLACE INTO automation_bindings VALUES (?,?)', (value['id'], encode(value)))
        else:
            db.execute('DELETE FROM automation_bindings WHERE id=?', (value,))
            db.execute("UPDATE automation_runs SET status='cancelled',finished=?,error='触发绑定已删除' WHERE binding_id=? AND status='queued'", (time.time(), value))


def remove_source(db, source):
    rows = db.execute('SELECT id FROM automation_bindings WHERE json_extract(data,\'$.source\')=?', (source,)).fetchall()
    apply(db, [('delete', row['id']) for row in rows])
    return len(rows)


BINDING_CHANGES = {'type': 'array', 'description': '可选绑定变更，与源同事务保存；未提及的绑定保留。新增省略id；编辑/删除须id与expected_version。',
    'items': object_schema({
        'action': {'type': 'string', 'enum': ['save', 'delete'], 'description': '默认 save；delete 为解绑'},
        'id': text('已有绑定 ID，新建省略'), 'expected_version': text('已有绑定的当前 version'),
        'target_kind': {'type': 'string', 'enum': ['wake', 'script'], 'description': '唤醒主Agent或运行已有脚本'},
        'prompt': text('wake 的任务正文，必填'), 'wake_details': text('wake 可选附加资料'),
        'script_id': text('script 的真实脚本 ID，必填'), 'params': {'type': 'object', 'additionalProperties': True, 'description': '按所选脚本参数定义填写'},
        'name': text('可选动作名称，省略自动命名'), 'enabled': {'type': 'boolean'},
        'source_params': {'type': 'object', 'additionalProperties': True, 'description': '可选事件载荷筛选，通常省略'},
        'on_failure': {'type': 'string', 'enum': ['none', 'wake', 'notify']},
        'failure_threshold': {'type': 'integer', 'minimum': 1, 'maximum': 100},
        'cooldown_seconds': {'type': 'integer', 'minimum': 30, 'maximum': 2592000},
        'send_result_to_source': {'type': 'boolean', 'description': '是否发送唤醒结果或失败通知到主对话源'},
    })}
