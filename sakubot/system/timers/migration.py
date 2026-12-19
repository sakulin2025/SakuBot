"""One-way idempotent migration; legacy tables remain an audit snapshot."""
import hashlib
import json
import time
from fnmatch import fnmatchcase

from sakubot.store import encode
from .timing import DEFAULTS, validate, calculate


MARKER = 'timers:event-sources:v1'


def migrate(service):
    store, db, scripts = service.store, service.db, service.plugin.runtime.scripts
    if store.kv_get(MARKER):
        return
    failures, moved = [], 0
    legacy = store.rows('SELECT * FROM schedules') if store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='schedules'") else []
    with db:
        for row in legacy:
            old = json.loads(row['data'])
            timing = 'once' if old.get('at') else 'interval' if old.get('interval_seconds') else 'daily'
            patch = {key: old[key] for key in DEFAULTS if key in old}
            patch.update(timing=timing, name=old.get('name') or row['id'])
            error, action = '', None
            try:
                data = validate(patch)
                mode = old.get('mode', 'wake')
                action = {'id': 'timer-' + row['id'], 'source': service.source(row['id']), 'name': data['name'][:100], 'target_kind': mode}
                if mode == 'script':
                    script = scripts.repo.get(old['script_id'])
                    action.update(script_id=old['script_id'], params=old.get('script_params', {}))
                    action.update({field: script.get(field, default) for field, default in
                                   [('on_failure', 'none'), ('failure_threshold', 1), ('cooldown_seconds', 3600), ('send_result_to_source', True)]})
                elif mode == 'wake':
                    action.update(prompt=old.get('content', ''), send_result_to_source=old.get('send_result_to_source', True))
                else:
                    raise ValueError('旧模式 ' + str(mode) + ' 需改为唤醒或脚本绑定')
                action = scripts.prepare_binding(action)
                if old.get('legacy_target') or old.get('target') not in (None, '', 'main', 'owner'):
                    error = '旧目标需人工确认，原始配置保留在 schedules'
                    data['enabled'] = False
            except Exception as exc:
                data = {**DEFAULTS, 'name': str(old.get('name') or row['id']), 'enabled': False}
                error, action = str(exc)[:300], None
            completed = timing == 'once' and not old.get('enabled', True) and row['next_at'] <= time.time()
            db.execute('INSERT OR IGNORE INTO timer_sources(id,data,version,next_at,completed,error) VALUES(?,?,1,?,?,?)',
                       (row['id'], encode(data), None if error or completed else row['next_at'], int(completed), error))
            if action:
                db.execute('INSERT OR IGNORE INTO automation_bindings VALUES(?,?)', (action['id'], encode(action)))
            if error:
                failures.append({'timer_id': row['id'], 'error': error})
            moved += 1
        groups = {}
        for binding in scripts.repo.list('bindings'):
            source = binding['source']
            if source != 'timers.schedule' and not source.startswith('timers.schedule.'):
                continue
            params = binding.get('source_params', {})
            digest = hashlib.sha256(encode(params).encode()).hexdigest()
            key = 'sub-' + digest[:24]
            try:
                data = validate({'name': '定时事件 ' + key[-8:], **{k: v for k, v in params.items() if k in DEFAULTS}})
                if source != 'timers.schedule' and not fnmatchcase('timers.schedule.' + data['timing'], source):
                    raise ValueError('旧定时事件名称与规则类型不匹配')
                changed = scripts.prepare_binding({**binding, 'source': service.source(key), 'source_params': {}})
                if key not in groups:
                    state = store.kv_get('automation:timer:' + digest, {})
                    done = bool(state.get('done'))
                    due = None if done else state.get('next_at') or calculate(data, time.time())
                    db.execute('INSERT OR IGNORE INTO timer_sources(id,data,version,next_at,completed) VALUES(?,?,1,?,?)', (key, encode(data), due, int(done)))
                    groups[key] = True
                db.execute('INSERT OR REPLACE INTO automation_bindings VALUES(?,?)', (changed['id'], encode(changed)))
            except Exception as exc:
                error = str(exc)[:300]
                preserved = {**binding, 'enabled': False, 'migration_error': error}
                db.execute('UPDATE automation_bindings SET data=? WHERE id=?', (encode(preserved), binding['id']))
                failures.append({'binding_id': binding['id'], 'error': error})
        db.execute('INSERT OR REPLACE INTO kv VALUES(?,?)', (MARKER, encode({'at': time.time(), 'tasks': moved, 'subscriptions': len(groups), 'failures': failures})))
    store.log('warning' if failures else 'info', 'timers', 'timer.sources.migrated', data={'tasks': moved, 'subscriptions': len(groups), 'failures': failures})
