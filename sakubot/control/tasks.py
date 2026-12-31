"""Shared task projection and plugin-owned task handles."""
import asyncio
import json
import time
import uuid

FIELDS = 'rowid AS seq,id,action,title,status,created,updated,requester,progress,stage,error'
ACTIVE = "status IN ('running','queued','restarting')"


RETRY_ACTIONS = {'plugin.git_install', 'plugin.marketplace_install', 'plugin.git_update', 'plugin.git_switch'}


class SystemTasks:
    def __init__(self, store, state):
        self.store = store
        self.state = state
        self.retries = {}
        columns = {row['name'] for row in store.rows('PRAGMA table_info(system_operations)')}
        for key, kind in [('title', "TEXT DEFAULT ''"), ('progress', 'INTEGER'), ('stage', "TEXT DEFAULT ''")]:
            if key not in columns:
                store.execute(f'ALTER TABLE system_operations ADD COLUMN {key} {kind}')
        if 'acknowledged' not in columns:
            store.execute('ALTER TABLE system_operations ADD COLUMN acknowledged INTEGER NOT NULL DEFAULT 1')
            store.execute(f'UPDATE system_operations SET acknowledged=0 WHERE {ACTIVE}')
        store.execute('CREATE INDEX IF NOT EXISTS system_tasks_unread ON system_operations(acknowledged)')

    def acknowledge(self, ids):
        if not ids:
            return
        self.store.execute(f'''UPDATE system_operations SET acknowledged=1
            WHERE id IN (SELECT value FROM json_each(?)) AND NOT ({ACTIVE})''', (json.dumps(ids),))
        for key in ids:
            self.retries.pop(key, None)
        self.publish()

    def retry(self, identifier, submit):
        row = self.get(identifier, private=True)
        if row['acknowledged'] or row['status'] != 'failed':
            raise ValueError('任务不可重试')
        if row['action'] in RETRY_ACTIONS:
            receipt = submit(row['action'], row['payload'])
        elif identifier in self.retries:
            plugin, callback = self.retries[identifier]
            task = plugin.system_task(row['title'], retry=callback)

            async def run():
                with task:
                    await callback(task)

            plugin.background(run())
            receipt = {'operation_id': task.id}
        else:
            raise ValueError('任务未提供重试操作')
        self.acknowledge([identifier])
        return receipt

    def publish(self):
        if self.state is not None:
            rows = self.store.rows(f'SELECT {FIELDS} FROM system_operations WHERE {ACTIVE} ORDER BY rowid DESC')
            self.state.set('systemTasks', rows)
            inbox = self.store.rows(f'SELECT {FIELDS} FROM system_operations WHERE acknowledged=0 ORDER BY rowid DESC')
            for row in inbox:
                row['retryable'] = row['status'] == 'failed' and (
                    row['action'] in RETRY_ACTIONS or row['id'] in self.retries)
            self.state.set('taskInbox', inbox)

    def history_changed(self):
        if self.state is not None:
            self.state.set('systemTaskHistory', uuid.uuid4().hex)

    def history(self, before=None):
        return self.store.rows(f'''SELECT {FIELDS} FROM system_operations
            WHERE NOT ({ACTIVE}) AND rowid < ? ORDER BY rowid DESC LIMIT 51''',
            (before if before is not None else 2**63-1,))

    def start(self, owner, title):
        if not isinstance(title, str) or not title.strip():
            raise ValueError('任务名称不能为空')
        identifier = uuid.uuid4().hex
        now = time.time()
        self.store.execute("""INSERT INTO system_operations
            (id,action,status,created,updated,boot_id,run_id,requester,payload,title,acknowledged)
            VALUES (?,'plugin.task','running',?,?,?,'',?,'{}',?,0)""",
            (identifier, now, now, self.boot_id, 'plugin:' + owner, title.strip()[:160]))
        self.publish()
        return Task(self, identifier)

    def interrupt_owner(self, owner):
        for key, (plugin, _) in list(self.retries.items()):
            if plugin.id == owner:
                del self.retries[key]
        self.publish()
        if self.store.execute("""UPDATE system_operations SET status='interrupted',updated=?,error='插件已卸载'
            WHERE requester=? AND status='running' AND action='plugin.task'""",
            (time.time(), 'plugin:' + owner)).rowcount:
            self.publish()
            self.history_changed()

    def progress(self, identifier, percent, message):
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError('进度必须是 0 到 100 的整数')
        if self.store.execute("""UPDATE system_operations SET progress=?,stage=?,updated=?
                WHERE id=? AND status='running'""", (percent, str(message)[:300], time.time(), identifier)).rowcount:
            self.publish()


class Task:
    def __init__(self, tasks, identifier):
        self._tasks = tasks
        self.id = identifier

    def progress(self, percent, message=''):
        self._tasks.progress(self.id, percent, message)

    def success(self, message=''):
        self._tasks.update(self.id, 'done', result={'message': str(message)[:300]})

    def warning(self, message):
        self._tasks.update(self.id, 'warning', result={'message': str(message)[:300]})

    def error(self, message):
        self._tasks.update(self.id, 'failed', error=str(message))

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, traceback):
        if kind is None:
            self.success()
        elif isinstance(exc, asyncio.CancelledError):
            self._tasks.update(self.id, 'cancelled')
        else:
            self.error(exc)
