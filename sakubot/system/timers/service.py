"""Durable named timers publish events, never execute the bound action directly."""
import asyncio
import json
import time
import uuid

from sakubot.automation import bindings
from sakubot.store import encode
from .timing import validate, calculate, signature


class TimerSources:
    def __init__(self, plugin):
        self.plugin = plugin
        self.store = plugin.runtime.store
        self.db = self.store.db
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS timer_sources (
          id TEXT PRIMARY KEY, data TEXT NOT NULL, version INTEGER NOT NULL,
          next_at REAL, completed INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS timer_events (
          id TEXT PRIMARY KEY, source_id TEXT NOT NULL, at REAL NOT NULL, payload TEXT NOT NULL,
          delivery_status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          retry_at REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS timer_events_source ON timer_events(source_id,at);
        CREATE INDEX IF NOT EXISTS timer_events_pending ON timer_events(delivery_status,retry_at);
        ''')
        from .migration import migrate
        migrate(self)

    @staticmethod
    def source(identifier):
        return 'timers.triggered.' + identifier

    def get(self, identifier, *, bound=None):
        row = self.store.one('SELECT * FROM timer_sources WHERE id=?', (identifier,))
        if not row:
            raise ValueError('定时源不存在，请先查询真实 ID')
        row.update(data=json.loads(row['data']), event_source=self.source(identifier), completed=bool(row['completed']))
        row.update(bindings.describe(self.plugin.runtime.scripts, row['event_source'], bound))
        return row

    def items(self):
        bound = self.plugin.runtime.scripts.bindings()
        return [self.get(row['id'], bound=bound) for row in self.store.rows('SELECT id FROM timer_sources ORDER BY rowid')]

    def upcoming(self, now, end):
        return self.store.rows("""SELECT id, json_extract(data, '$.name') AS name, max(next_at, ?) AS at
            FROM timer_sources
            WHERE completed=0 AND json_extract(data, '$.enabled')=1 AND next_at<?
            ORDER BY at, id""", (now, end))

    @staticmethod
    def check_version(row, expected):
        if type(expected) is not int or expected != row['version']:
            raise ValueError('定时源版本已变化或未提供 expected_version，请重新读取')

    def save(self, identifier, patch, expected, changes=None):
        old = self.get(identifier) if identifier else None
        if old:
            self.check_version(old, expected)
        data = validate(patch, old['data'] if old else None)
        changed = old is None or signature(data) != signature(old['data'])
        due = calculate(data, time.time()) if changed or old and old['next_at'] is None and not old['completed'] else old['next_at']
        completed = False if changed else old['completed']
        identifier = identifier or uuid.uuid4().hex[:12]
        prepared = bindings.prepare(self.plugin.runtime.scripts, self.source(identifier), changes)
        with self.db:
            if old:
                self.db.execute("UPDATE timer_sources SET data=?,version=version+1,next_at=?,completed=?,error='' WHERE id=?",
                                (encode(data), due, int(completed), identifier))
            else:
                self.db.execute('INSERT INTO timer_sources(id,data,version,next_at,completed) VALUES(?,?,1,?,?)',
                                (identifier, encode(data), due, int(completed)))
            bindings.apply(self.db, prepared)
        self.plugin.runtime.scripts.spawn(self.plugin.runtime.scripts.sources.reconcile())
        return self.get(identifier)

    def delete(self, identifier, expected):
        self.check_version(self.get(identifier), expected)
        with self.db:
            removed = bindings.remove_source(self.db, self.source(identifier))
            self.db.execute('DELETE FROM timer_sources WHERE id=?', (identifier,))
        self.plugin.runtime.scripts.spawn(self.plugin.runtime.scripts.sources.reconcile())
        return {'deleted': identifier, 'deleted_bindings': removed}

    def history(self, identifier='', limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('limit 须为 1～200')
        if before is not None and (type(before) not in (int, float) or not 0 < before < float('inf')):
            raise ValueError('before 须为正 Unix 秒')
        where, args = [], []
        if identifier:
            where.append('source_id=?'); args.append(identifier)
        if before is not None:
            where.append('at<?'); args.append(before)
        rows = self.store.rows('SELECT * FROM timer_events' + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY at DESC LIMIT ?', (*args, limit))
        return {'items': [{**row, 'payload': json.loads(row['payload'])} for row in rows],
                'next_before': rows[-1]['at'] if len(rows) == limit else None}

    def tick(self):
        now = time.time()
        rows = self.store.rows("SELECT * FROM timer_sources WHERE next_at<=? AND completed=0 AND json_extract(data,'$.enabled')=1 ORDER BY next_at LIMIT 100", (now,))
        for row in rows:
            data = json.loads(row['data'])
            try:
                completed = data['timing'] == 'once'
                due = None if completed else calculate(data, time.time())
                uid = f"timer:{row['id']}:{row['version']}:{row['next_at']}"
                payload = {'timer_id': row['id'], 'name': data['name'], 'timing': data['timing'],
                           'scheduled_at': row['next_at'], 'observed_at': now, 'timezone': data['timezone']}
                with self.db:
                    self.db.execute('INSERT OR IGNORE INTO timer_events(id,source_id,at,payload) VALUES(?,?,?,?)',
                                    (uid, row['id'], now, encode(payload)))
                    self.db.execute('UPDATE timer_sources SET next_at=?,completed=? WHERE id=?', (due, int(completed), row['id']))
            except Exception as exc:
                data['enabled'] = False
                with self.db:
                    self.db.execute('UPDATE timer_sources SET data=?,error=?,version=version+1 WHERE id=?',
                                    (encode(data), str(exc)[:300], row['id']))
                self.store.log('error', 'timers', 'timer.scheduler.failed', data={'timer_id': row['id'], 'error': str(exc)[:300]})

    async def flush(self):
        for row in self.store.rows("SELECT * FROM timer_events WHERE delivery_status='pending' AND retry_at<=? ORDER BY at LIMIT 100", (time.time(),)):
            if self.plugin.runtime.scripts.stopping:
                break
            try:
                await self.plugin.emit_trigger('triggered.' + row['source_id'], json.loads(row['payload']), uid=row['id'], retry_on_full=True)
            except Exception as exc:
                attempts = row['attempts'] + 1
                with self.db:
                    self.db.execute('UPDATE timer_events SET attempts=?,retry_at=?,error=? WHERE id=?',
                                    (attempts, time.time() + min(300, 2 ** min(attempts, 8)), str(exc)[:300], row['id']))
                self.store.log('warning', 'timers', 'timer.delivery.failed', data={'event_id': row['id'], 'error': str(exc)[:300]})
            else:
                with self.db:
                    self.db.execute("UPDATE timer_events SET delivery_status='delivered',error='' WHERE id=?", (row['id'],))

    async def loop(self):
        while True:
            try:
                if self.plugin.runtime.sources_started:
                    self.tick()
                    await self.flush()
            except Exception as exc:
                self.store.log('error', 'timers', 'timer.loop.failed', data={'error': str(exc)[:300]})
            await asyncio.sleep(1)
