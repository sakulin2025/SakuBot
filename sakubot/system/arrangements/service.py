"""One persisted random clock; logical events and their delivery are independent."""
import asyncio
import copy
import json
import random
import time
import uuid

from sakubot.config import ArrangementScheduleSettings
from sakubot.store import encode
from .rules import validate, in_window, local_day
from sakubot.automation import bindings


ACTIVITY_COOLDOWN_MINUTES = 5


class Arrangements:
    def __init__(self, plugin):
        self.plugin = plugin
        self.runtime = plugin.runtime
        self.store = self.runtime.store
        self.db = self.store.db
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS arrangement_settings (
          id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL, version INTEGER NOT NULL,
          next_at REAL, last_result TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS arrangements (
          id TEXT PRIMARY KEY, data TEXT NOT NULL, version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS arrangement_rounds (
          id TEXT PRIMARY KEY, at REAL NOT NULL, arrangement_id TEXT NOT NULL,
          data TEXT NOT NULL, payload TEXT NOT NULL, delivery_status TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0,
          error TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS arrangement_daily ON arrangement_rounds(arrangement_id,at);
        CREATE INDEX IF NOT EXISTS arrangement_outbox ON arrangement_rounds(delivery_status,retry_at);
        ''')
        self._migrate_priority()
        saved = self.runtime.config.settings.arrangement_schedule
        legacy = self.store.one('SELECT data,version FROM arrangement_settings WHERE id=1')
        if saved is None:
            data = json.loads(legacy['data']) if legacy else {}
            data.pop('timezone', None)
            version = legacy['version'] if legacy else 1
            saved = ArrangementScheduleSettings(data=data, version=version, clock_version=version)
            self.runtime.control.configuration.save_managed(arrangement_schedule=saved)
        if legacy is None:
            next_at = self.next_time(saved.data, time.time()) if saved.data['enabled'] else None
            self.store.execute('INSERT INTO arrangement_settings(id,data,version,next_at) VALUES(1,?,?,?)',
                               (encode(saved.data), saved.clock_version, next_at))
        self.config()

    def _migrate_priority(self):
        # Legacy weights overlap the new levels, so mark the conversion atomically.
        with self.db:
            marker = self.db.execute("INSERT OR IGNORE INTO kv(key,value) VALUES('arrangements.priority_levels_v1','true')")
            if marker.rowcount:
                self.db.execute("""
                    UPDATE arrangements SET data=json_set(data,'$.priority',3), version=version+1
                    WHERE json_type(data,'$.priority') IN ('integer','real')
                """)

    @staticmethod
    def next_time(config, now):
        return now + random.uniform(config['interval_minutes'] - config['jitter_minutes'],
                                    config['interval_minutes'] + config['jitter_minutes']) * 60

    def config(self):
        saved = self.runtime.config.settings.arrangement_schedule
        row = self.store.one('SELECT id,version,next_at,last_result FROM arrangement_settings WHERE id=1')
        next_at = row['next_at']
        if row['version'] < saved.clock_version:
            # Reapply a committed clock change if the worker stopped before updating SQLite.
            next_at = saved.clock_deadline
            self.store.execute('UPDATE arrangement_settings SET version=?,next_at=? WHERE id=1',
                               (saved.clock_version, next_at))
        return {'id': row['id'], 'data': {**copy.deepcopy(saved.data), 'timezone': self.runtime.config.settings.timezone}, 'version': saved.version, 'next_at': next_at,
                'last_result': json.loads(row['last_result'])}

    @staticmethod
    def check_version(row, expected):
        if type(expected) is not int or expected != row['version']:
            raise ValueError('版本已变化或未提供 expected_version，请重新查询后编辑')

    def configure(self, patch, expected_version):
        previous = self.config()
        if type(expected_version) is not int or expected_version != previous['version']:
            raise RuntimeError('安排调度配置已更新，请重新查询后编辑')
        saved = self.runtime.config.settings.arrangement_schedule
        if isinstance(patch, dict) and 'timezone' in patch:
            if patch['timezone'] != self.runtime.config.settings.timezone:
                raise ValueError('请在系统维护中修改全局时区')
            patch = {k: v for k, v in patch.items() if k != 'timezone'}
        data = validate(patch, saved.data, config=True)
        if data == saved.data:
            return previous
        version = saved.version + 1
        updates = {'data': data, 'version': version}
        clock_changed = data['enabled'] != saved.data['enabled'] or (
            data['enabled'] and any(data[key] != saved.data[key] for key in ('interval_minutes', 'jitter_minutes')))
        if clock_changed:
            deadline = self.next_time(data, time.time()) if data['enabled'] else None
            updates.update(clock_version=version, clock_deadline=deadline)
        self.runtime.control.configuration.save_managed(arrangement_schedule=saved.model_copy(update=updates))
        return self.config()

    def get(self, identifier):
        row = self.store.one('SELECT * FROM arrangements WHERE id=?', (identifier,))
        if not row:
            raise ValueError('安排不存在，请先查询实际 ID')
        return {**row, 'data': json.loads(row['data']), 'event_source': 'arrangements.triggered.' + row['id']}

    def items(self):
        return [self.get(row['id']) for row in self.store.rows('SELECT id FROM arrangements ORDER BY rowid')]

    def save(self, identifier, patch, expected_version, changes=None):
        previous = self.get(identifier) if identifier else None
        if previous:
            self.check_version(previous, expected_version)
        data = validate(patch, previous['data'] if previous else None)
        identifier = identifier or uuid.uuid4().hex
        source = 'arrangements.triggered.' + identifier
        prepared = bindings.prepare(self.plugin.runtime.scripts, source, changes)
        with self.db:
            if previous:
                self.db.execute('UPDATE arrangements SET data=?,version=version+1 WHERE id=?', (encode(data), identifier))
            else:
                self.db.execute('INSERT INTO arrangements VALUES(?,?,1)', (identifier, encode(data)))
            bindings.apply(self.db, prepared)
        self.plugin.runtime.scripts.spawn(self.plugin.runtime.scripts.sources.reconcile())
        return {**self.get(identifier), **bindings.describe(self.plugin.runtime.scripts, source)}

    def delete(self, identifier, expected_version):
        self.check_version(self.get(identifier), expected_version)
        with self.db:
            removed = bindings.remove_source(self.db, 'arrangements.triggered.' + identifier)
            self.db.execute('DELETE FROM arrangements WHERE id=?', (identifier,))
        self.plugin.runtime.scripts.spawn(self.plugin.runtime.scripts.sources.reconcile())
        return {'deleted': identifier, 'deleted_bindings': removed}

    def state_match(self, data):
        return self.plugin.runtime.states.conditions(data['state_conditions'], mode=data['condition_mode'], unknown='block')

    def activity_paused(self, now):
        activity = self.runtime.main_activity
        resume_at = activity.resume_at(ACTIVITY_COOLDOWN_MINUTES)
        return bool(activity.snapshot()['active_run_id']) or (resume_at is not None and now < resume_at)

    def global_status(self, data, now, local):
        blocked = {'matched': False, 'items': []}
        if not data['enabled']:
            return 'paused', blocked
        if self.activity_paused(now):
            return 'activity_cooldown', blocked
        if not in_window(data, local):
            return 'outside_window', blocked
        conditions = self.state_match(data)
        return ('' if conditions['matched'] else 'conditions'), conditions

    def evaluate(self, now=None, *, config=None):
        now = time.time() if now is None else now
        config = self.config() if config is None else config
        data = config['data']
        local, begin, end = local_day(now, data['timezone'])
        reason, conditions = self.global_status(data, now, local)
        counts = {row['arrangement_id']: row['count'] for row in self.store.rows(
            "SELECT arrangement_id,count(*) AS count FROM arrangement_rounds WHERE arrangement_id!='' AND at>=? AND at<? GROUP BY arrangement_id",
            (begin, end))}
        items = self.items()
        bound = self.plugin.runtime.scripts.bindings()
        for item in items:
            own = item['data']
            count = counts.get(item['id'], 0)
            exhausted = own['daily_max'] is not None and count >= own['daily_max']
            blocked = 'disabled' if not own['enabled'] else 'daily_limit' if exhausted else reason
            match = {'matched': False, 'items': []}
            if not blocked:
                blocked = '' if in_window(own, local) else 'outside_item_window'
                if not blocked:
                    match = self.state_match(own)
                    if not match['matched']:
                        blocked = 'item_conditions'
            item.update(today_count=count, eligible=not blocked, reason=blocked, conditions=match)
            item.update(bindings.describe(self.plugin.runtime.scripts, item['event_source'], bound))
        return {'config': config, 'at': now, 'local_date': str(local.date()),
                'reason': reason, 'conditions': conditions, 'items': items,
                'pending_deliveries': self.store.one("SELECT count(*) AS n FROM arrangement_rounds WHERE delivery_status='pending'")['n']}

    def history(self, identifier='', limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('limit 须为 1～200')
        if before is not None and (type(before) not in (int, float) or not 0 < before < float('inf')):
            raise ValueError('before 须为正 Unix 秒')
        where, args = [], []
        if identifier:
            where.append('arrangement_id=?'); args.append(identifier)
        if before is not None:
            where.append('at<?'); args.append(before)
        rows = self.store.rows('SELECT * FROM arrangement_rounds' + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY at DESC LIMIT ?', (*args, limit))
        return {'items': [{**row, 'data': json.loads(row['data']), 'payload': json.loads(row['payload'])} for row in rows],
                'next_before': rows[-1]['at'] if len(rows) == limit else None}

    def tick(self):
        now = time.time()
        config = self.config()
        if not config['data']['enabled'] or config['next_at'] is None or config['next_at'] > now:
            return
        if self.activity_paused(now):
            return
        # No awaits, committing wrappers or external actions inside this transaction.
        with self.db:
            snapshot = self.evaluate(now, config=config)
            candidates = [item for item in snapshot['items'] if item['eligible']]
            chosen = None
            if candidates:
                # Scaling avoids overflow when several individually finite weights are large.
                scale = max(item['data']['priority'] for item in candidates)
                chosen = random.choices(candidates, weights=[item['data']['priority'] / scale for item in candidates], k=1)[0]
            identifier = uuid.uuid4().hex
            result = {'round_id': identifier, 'at': now, 'scheduled_at': config['next_at'],
                      'reason': 'triggered' if chosen else snapshot['reason'] or 'no_candidates',
                      'arrangement_id': chosen['id'] if chosen else '',
                      'name': chosen['data']['name'] if chosen else '', 'candidate_count': len(candidates)}
            payload = {'arrangement_id': chosen['id'], 'name': chosen['data']['name'],
                       'priority': chosen['data']['priority'], 'round_id': identifier,
                       'triggered_at': now, 'scheduled_at': config['next_at'],
                       'local_date': snapshot['local_date'], 'timezone': config['data']['timezone'],
                       'today_count': chosen['today_count'] + 1} if chosen else {}
            self.db.execute('INSERT INTO arrangement_rounds(id,at,arrangement_id,data,payload,delivery_status) VALUES(?,?,?,?,?,?)',
                            (identifier, now, result['arrangement_id'], encode(result), encode(payload), 'pending' if chosen else 'none'))
            self.db.execute('UPDATE arrangement_settings SET next_at=?,last_result=? WHERE id=1',
                            (self.next_time(config['data'], time.time()), encode(result)))

    async def flush(self):
        for row in self.store.rows("SELECT * FROM arrangement_rounds WHERE delivery_status='pending' AND retry_at<=? ORDER BY at LIMIT 100", (time.time(),)):
            if self.plugin.runtime.scripts.stopping:
                break
            try:
                await self.plugin.emit_trigger('triggered.' + row['arrangement_id'], json.loads(row['payload']),
                                               uid='arrangement:' + row['id'], retry_on_full=True)
            except Exception as exc:
                attempts = row['attempts'] + 1
                error = str(exc)[:300]
                with self.db:
                    self.db.execute('UPDATE arrangement_rounds SET attempts=?,retry_at=?,error=? WHERE id=?',
                                    (attempts, time.time() + min(300, 2 ** min(attempts, 8)), error, row['id']))
                self.store.log('warning', 'arrangements', 'arrangement.delivery.failed', data={'round_id': row['id'], 'error': error})
            else:
                with self.db:
                    self.db.execute("UPDATE arrangement_rounds SET delivery_status='delivered',error='' WHERE id=?", (row['id'],))

    async def loop(self):
        while True:
            try:
                # Registry.start may yield before all providers and the automation bus are ready.
                if self.plugin.runtime.sources_started:
                    self.tick()
                    await self.flush()
            except Exception as exc:
                self.store.log('error', 'arrangements', 'arrangement.scheduler.failed', data={'error': str(exc)[:300]})
            await asyncio.sleep(1)
