"""Durable lifecycle clock for actual main-conversation runs."""
import asyncio
import time


class MainActivity:
    key = 'runtime:main_activity'

    def __init__(self, runtime):
        self.runtime = runtime
        self.changed = asyncio.Event()
        self.record = runtime.store.kv_get(self.key, {
            'active_run_id': None, 'started_at': None, 'last_run_id': None,
            'finished_at': None, 'status': None, 'revision': 0,
        })

    def snapshot(self):
        return dict(self.record)

    def save(self):
        self.runtime.store.kv_set(self.key, self.record)
        self.changed.set()

    def recover(self):
        active = self.record['active_run_id']
        if active:
            row = self.runtime.store.one('SELECT status,finished FROM runs WHERE id=?', (active,))
            self.finish(active, (row or {}).get('status') or 'interrupted',
                        (row or {}).get('finished') or time.time())
        elif not self.record['last_run_id']:
            row = self.runtime.store.one("""SELECT r.id,r.started,r.finished,r.status FROM runs r
                JOIN events e ON e.id=r.event_id
                WHERE e.kind='wake' AND e.target='main' AND r.finished IS NOT NULL
                  AND r.status IN ('done','failed','interrupted')
                  AND coalesce(json_extract(r.trace,'$.manual_compression'),0)=0
                  AND coalesce(json_extract(r.trace,'$.context_maintenance'),0)=0
                ORDER BY r.finished DESC LIMIT 1""")
            if row:
                self.record.update(started_at=row['started'], active_run_id=row['id'])
                self.finish(row['id'], row['status'], row['finished'])

    def begin(self, run_id, started_at):
        self.record.update(active_run_id=run_id, started_at=started_at,
                           revision=self.record['revision'] + 1)
        self.save()

    def finish(self, run_id, status, finished_at=None):
        if self.record['active_run_id'] != run_id:
            return self.snapshot()
        self.record.update(active_run_id=None, last_run_id=run_id,
                           finished_at=finished_at or time.time(), status=status,
                           revision=self.record['revision'] + 1)
        self.save()
        return self.snapshot()

    def has_pending(self):
        return bool(self.runtime.store.one("""SELECT id FROM events
            WHERE kind='wake' AND target='main' AND status='pending'
              AND (expires=0 OR expires>?) LIMIT 1""", (time.time(),)))

    def resume_at(self, minutes):
        finished = self.record['finished_at']
        return finished + minutes * 60 if finished is not None else None
