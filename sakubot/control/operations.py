import json
import re
import time
import uuid

from ..store import encode
from .tasks import SystemTasks


def _redact_url(value):
    if not isinstance(value, str):
        return value
    text = re.sub(r'([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@', r'\1', value)
    return re.sub(r'^[A-Za-z0-9._-]+@([A-Za-z0-9.-]+:.+)$', r'\1', text)


def redact(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            lower = key.lower()
            if lower in ('authorization','token','secret','password','api_key') or lower.endswith(('_token','_secret','_password','_api_key')):
                result[key] = '***'
            elif lower == 'url' or lower.endswith('_url'):
                result[key] = _redact_url(item)
            else:
                result[key] = redact(item)
        return result
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


class Operations(SystemTasks):
    def __init__(self, store, boot_id, state=None):
        self.store, self.boot_id = store, boot_id
        store.db.executescript('''CREATE TABLE IF NOT EXISTS system_operations (
            id TEXT PRIMARY KEY, action TEXT NOT NULL, status TEXT NOT NULL,
            created REAL NOT NULL, updated REAL NOT NULL, boot_id TEXT NOT NULL,
            run_id TEXT NOT NULL, requester TEXT NOT NULL, payload TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT '{}', result TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '', logs TEXT NOT NULL DEFAULT '');
            CREATE INDEX IF NOT EXISTS system_operations_queue ON system_operations(status,created);''')
        if 'context' not in {row['name'] for row in store.rows('PRAGMA table_info(system_operations)')}:
            store.execute("ALTER TABLE system_operations ADD COLUMN context TEXT NOT NULL DEFAULT '{}'")
        store.execute("""CREATE INDEX IF NOT EXISTS system_operations_notify
            ON system_operations(created) WHERE json_extract(context,'$.notify')=1""")
        super().__init__(store, state)
        store.execute("UPDATE system_operations SET status='interrupted',updated=?,error='进程中断；未自动重放，先检查实际状态' WHERE status='running'", (time.time(),))

        self.publish()

    def create(self, action, payload, run_id='', requester='console', context=None):
        identifier = uuid.uuid4().hex
        now = time.time()
        self.store.execute('INSERT INTO system_operations(id,action,status,created,updated,boot_id,run_id,requester,payload,context,title,acknowledged) VALUES(?,?,\'queued\',?,?,?,?,?,?,?,?,0)',
            (identifier, action, now, now, self.boot_id, run_id, requester, encode(payload), encode(context or {}),
             str(payload.get('package_id') or payload.get('id') or '')[:160]))
        self.publish()
        return self.get(identifier)

    def get(self, identifier, private=False):
        row = self.store.one('SELECT * FROM system_operations WHERE id=?', (identifier,))
        if not row:
            raise ValueError('管理操作不存在')
        row['payload'], row['result'], row['context'] = json.loads(row['payload']), json.loads(row['result']), json.loads(row['context'])
        return row if private else redact(row)

    def list(self, limit=100):
        return [self.get(row['id']) for row in self.store.rows('SELECT id FROM system_operations ORDER BY created DESC LIMIT ?', (limit,))]

    def update(self, identifier, status, *, result=None, error='', context=None):
        message = str(result.get('message', ''))[:300] if isinstance(result, dict) else ''
        if isinstance(result, dict) and result.get('restart_recommended'):
            message = '依赖声明已变化，建议重启系统'
        changed = self.store.execute('''UPDATE system_operations
            SET status=?,updated=?,result=?,error=?,context=coalesce(?,context),
            progress=CASE WHEN ?='done' THEN 100 ELSE progress END,
            stage=CASE WHEN ? IN ('done','warning') THEN ? ELSE stage END
            WHERE id=? AND (action='system.restart' OR status IN ('queued','running','restarting'))''',
            (status, time.time(), encode(result or {}), error[:1000],
             encode(context) if context is not None else None, status, status,
             message, identifier))
        if not changed.rowcount:
            return
        if status == 'done' and self.state is not None:
            if self.store.one('SELECT action FROM system_operations WHERE id=?', (identifier,))['action'].startswith('plugin.'):
                self.state.set('pluginTaskRevision', identifier)
        if status != 'failed':
            self.retries.pop(identifier, None)
        self.publish()
        if status in ('warning', 'done', 'failed', 'cancelled', 'interrupted'):
            self.history_changed()

    def log(self, identifier, message):
        self.store.execute('UPDATE system_operations SET logs=substr(logs || ?,-30000),updated=? WHERE id=?',
            (str(message), time.time(), identifier))

    def cancel(self, identifier):
        if not self.store.execute("UPDATE system_operations SET status='cancelled',updated=? WHERE id=? AND status='queued'", (time.time(), identifier)).rowcount:
            raise ValueError('仅可取消尚未执行的管理操作')
        self.publish()
        self.history_changed()
        return self.get(identifier)
