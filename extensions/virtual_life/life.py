"""Virtual routine state and dispatch. Ordinary activities have no mandated outcome."""

import asyncio
import time
import uuid
from datetime import datetime, timedelta

from .routine import ZONE, delay_seconds, routine

WAKE_TIMEOUT = 600
REFLECTION_GOAL = (
    '睡前反思时间到了。简单回顾今天实际发生的事，选择明早适合带入的一个情绪。'
    '用 virtual_life_reflect 记录情绪名称、0–100 的心情分和可选原因。'
)


class LifeCore:
    def initialize_routine(self):
        now = time.time()
        if self.state.get('routine') is None:
            legacy = self.state.get('emotion_state') or {}
            loneliness = legacy.get('anchors', {}).get('loneliness') or {'value': 10, 'at': now}
            self.state.set('routine', {
                'day': '', 'energy': 100, 'loneliness': loneliness,
                'mood': {'name': '平静', 'intensity': 68}, 'next_mood': None, 'contacts': [],
                'reflection_day': '', 'last_reflection': 0, 'next_activity_at': 0,
            })
        self.affect.declare('vl_energy', '精力', compute=lambda: round(self.energy()))
        self.affect.declare('vl_loneliness', '孤独感', compute=lambda: self.loneliness())
        self.affect.declare('vl_mood', '情绪', compute=lambda: self.state.get('routine')['mood']['intensity'])
        self.states.declare('activity', '虚拟人生活动', type='string', access='readonly')
        self.states.declare('asleep', '虚拟人生睡眠中', type='boolean', access='readonly')
        self.affect.context_provider(self.affect_context, with_invocation=True)
        self.sync_routine(datetime.now(ZONE))

    def affect_context(self, invocation):
        events = invocation.metadata.get('wake_events', [])
        if not events or events[-1]['id'] != invocation.metadata.get('_life_owner_wake_id'):
            return ''
        now = datetime.now(ZONE)
        _, _, sleep = routine(now, self.config)
        if now < sleep:
            return ''
        return ('【作息状态】\n现在是你的睡眠时间（%s–%s）。保持简短、带一点困意的语气；'
                '可以自然提醒主人也早点休息。照常理解和处理消息。'
                % (self.config['sleep_start'], self.config['sleep_end']))

    def energy(self, now=None, data=None):
        now = datetime.now(ZONE) if now is None else now
        data = self.state.get('routine') if data is None else data
        wake, _, sleep = routine(now, self.config)
        if data['day'] != wake.date().isoformat():
            return 100
        since = data.get('energy_recovery_since')
        if since is None:
            return data['energy']
        seconds = max(0, min(now, sleep).timestamp() - max(since, wake.timestamp()))
        return min(100, data['energy'] + seconds * self.config['energy_recovery_per_hour'] / 3600)

    def loneliness(self, now=None):
        anchor = self.state.get('routine')['loneliness']
        elapsed = max(0, (time.time() if now is None else now) - anchor['at']) / 3600
        return round(min(100, max(0, anchor['value'] + elapsed * self.config['loneliness_rate'])))

    def set_state(self, key, value, **details):
        old = self.states.read(self.id + '.' + key)
        if old['status'] == 'unavailable':
            return
        if old['status'] != 'valid' or old['value'] != value or any(
            old['metadata'].get(name) != detail for name, detail in details.items()
        ):
            self.states.update(key, value, metadata=details)

    def sync_routine(self, now):
        wake, _, sleep = routine(now, self.config)
        data = self.state.get('routine')
        day = wake.date().isoformat()
        old_mood = data['mood']['intensity']
        changed = data['day'] != day
        if changed:
            data.update(day=day, energy=100)
            data['next_activity_at'] = now.timestamp() + self.activity_interval(100)
        if changed or 'energy_recovery_since' not in data:
            data['energy_recovery_since'] = None if self.activity_running() else now.timestamp()
            changed = True
        pending_mood = data['next_mood']
        if pending_mood and pending_mood['day'] <= day:
            data.update(mood={'name': pending_mood['name'], 'intensity': pending_mood['intensity']},
                        next_mood=None)
            changed = True
        if changed:
            self.state.set('routine', data)
            new_mood = data['mood']['intensity']
            if self.runtime.sources_started and (old_mood < 50) != (new_mood < 50):
                self.publish_trigger('mood.notable', {'previous': old_mood, 'value': new_mood, 'at': now.timestamp()})
        asleep = now >= sleep
        self.set_state('asleep', asleep)
        affect = {'affect_kind': 'computed', 'by': self.id}
        self.set_state('affect_vl_energy', round(self.energy(now, data)), note='', **affect)
        loneliness = self.loneliness(now.timestamp())
        note = self.config['loneliness_prompt'].strip() if loneliness > self.config['loneliness_threshold'] else ''
        self.set_state('affect_vl_loneliness', loneliness, note=note, **affect)
        self.set_state('affect_vl_mood', data['mood']['intensity'], note=data['mood']['name'], **affect)
        return data

    def activity_interval(self, energy):
        return delay_seconds(self.config['interval_min_minutes'], self.config['interval_max_minutes'], energy)

    def activity_running(self):
        pending = self.state.get('pending')
        return bool(pending and (pending.get('execution_started_at') or 'accounting_version' not in pending))

    def automatic_pause(self, now=None):
        now = time.time() if now is None else now
        activity = self.runtime.main_activity.snapshot()
        current = self.runtime.current_run
        if activity['active_run_id'] or current:
            reason = '上下文整理中' if current and current.get('kind') == 'compression' else '主会话运行中'
            return {'paused': True, 'pause_reason': reason, 'resume_at': None}
        resume = self.runtime.main_activity.resume_at(self.config['main_idle_minutes'])
        if self.runtime.main_activity.has_pending():
            return {'paused': True, 'pause_reason': '主会话待处理', 'resume_at': resume}
        paused = resume is not None and now < resume
        return {'paused': paused, 'pause_reason': '主会话结束后等待' if paused else '', 'resume_at': resume}

    def on_main_started(self, event):
        pending = self.state.get('pending')
        if self.activity_matches(event['invocation'], pending):
            self.begin_pending_activity(pending, datetime.now(ZONE))
            return
        self.suspend_automatic()

    def on_main_finished(self, event):
        self.sync_routine(datetime.now(ZONE))

    def suspend_automatic(self):
        pending = self.state.get('pending')
        if not pending or pending['kind'] != 'free' or pending['source'] != 'autonomous':
            return
        if pending['mode'] == 'normal':
            if not self.cancel_wake(pending['uid'])['cancelled']:
                return
            if 'accounting_version' not in pending:
                self.refund_legacy_queue(pending)
        else:
            if pending.get('execution_started_at'):
                return
            if self._activity_job and not self._activity_job.done():
                self._activity_job.cancel()
        self.finish(pending, 'cancelled')

    def refund_legacy_queue(self, pending):
        """Only old, confirmed-pending normal wakes were charged on enqueue."""
        now = datetime.now(ZONE)
        data = self.sync_routine(now)
        if data['day'] == pending['day']:
            data['energy'] = min(100, self.energy(now, data) + self.config['energy_cost'])
            data['energy_recovery_since'] = now.timestamp()
            data['next_activity_at'] = min(data['next_activity_at'], pending['started'])
            self.state.set('routine', data)
        key = 'day:' + pending['day']
        self.state.set(key, max(0, self.state.get(key, 0) - 1))
        plan = pending.get('plan')
        if plan:
            rows = self.plan_records()
            for row in rows:
                usage = row.get('_usage', {})
                if row['id'] == plan['id'] and usage.get('day') == pending['day']:
                    usage['count'] = max(0, usage.get('count', 0) - 1)
            self.state.set('plans', rows)

    def begin_pending_activity(self, pending, now):
        current = self.state.get('pending')
        if not current or current['uid'] != pending['uid'] or current.get('execution_started_at'):
            return
        current['execution_started_at'] = now.timestamp()
        if current.get('accounting_version') == 2 and not current.get('charged'):
            data = self.sync_routine(now)
            energy = self.energy(now, data)
            data.update(energy=energy, energy_recovery_since=None)
            current['day'] = data['day']
            if current.get('plan'):
                self.record_plan_use(current['plan']['id'], now)
            if current['kind'] == 'reflection':
                data['reflection_day'] = current['day']
            else:
                data['energy'] = max(0, energy - self.config['energy_cost'])
                if current['source'] == 'autonomous':
                    key = 'day:' + current['day']
                    self.state.set(key, self.state.get(key, 0) + 1)
                data['next_activity_at'] = now.timestamp() + self.activity_interval(data['energy'])
            self.state.set('routine', data)
            current['charged'] = True
        self.consume_plan(current.get('plan'))
        self.state.set('pending', current)
        self.sync_routine(now)

    def on_main_source_wakes(self, invocation, events):
        now = datetime.now(ZONE)
        data = self.sync_routine(now)
        known = set(data['contacts'])
        fresh = [event for event in events if event['id'] not in known]
        if fresh:
            data['contacts'] = (data['contacts'] + [event['id'] for event in fresh])[-1024:]
            current = self.loneliness(now.timestamp())
            data['loneliness'] = {'value': max(0, current - self.config['loneliness_relief'] * len(fresh)),
                                  'at': now.timestamp()}
            self.state.set('routine', data)
            self.sync_routine(now)
        latest = events[-1]
        invocation.metadata['_life_owner_wake_id'] = latest['id'] if latest['is_owner'] else None
        owner_contact = any(event['is_owner'] for event in events)
        if owner_contact and invocation.metadata.pop('_life_wake_active', False):
            invocation.inject_context(
                '已收到新的主会话消息。暂停本轮虚拟人生活动，优先处理主人的最新消息。',
                source=self.id, category='requirement', role='user',
            )

    def conditions_ok(self):
        return self.runtime.states.conditions(
            self.config.get('state_conditions', []), self.config.get('condition_mode', 'all'),
            self.config.get('unknown_state_policy', 'block'),
        )['matched']

    async def start_activity(self, invocation, args):
        goal = args.get('goal', '')
        if not isinstance(goal, str) or len(goal) > 4000:
            raise ValueError('活动目标最多 4000 字')
        now = datetime.now(ZONE)
        self.resolve_pending()
        self.sync_routine(now)
        _, _, sleep = routine(now, self.config)
        if now >= sleep:
            return {'started': False, 'reason': '当前是睡眠时间', 'counted': False}
        if not self.runtime.agents.profile('main')['ready'] or not self.runtime.config.settings.enabled:
            return {'started': False, 'reason': '主智能体未就绪', 'counted': False}
        if not self.conditions_ok():
            return {'started': False, 'reason': '当前状态条件不满足', 'counted': False}
        started = await self.dispatch(now, 'free', 'manual', goal=goal.strip())
        return {'started': started, 'reason': '' if started else '已有活动正在进行', 'counted': False}

    async def dispatch(self, now, kind, source, *, goal=''):
        if self.state.get('pending'):
            return False
        if kind == 'free' and source == 'autonomous' and self.automatic_pause(now.timestamp())['paused']:
            return False
        wake, _, sleep = routine(now, self.config)
        if now >= sleep:
            return False
        data = self.state.get('routine')
        energy = self.energy(now, data)
        plan = None
        mode = self.config['wake_mode']
        if kind == 'reflection':
            goal = REFLECTION_GOAL
        elif not goal:
            plan = self.select_plan(now, energy=round(energy), loneliness=self.loneliness(now.timestamp()))
            goal = plan['guidance'] if plan else self.config['default_prompt'].strip()
            goal = goal or '按你自己的兴趣决定此刻要不要做点什么。'
        uid = 'vl:' + uuid.uuid4().hex
        pending = {'uid': uid, 'day': wake.date().isoformat(), 'mode': mode, 'kind': kind, 'source': source,
                   'started': now.timestamp(), 'expires': sleep.timestamp(), 'plan': plan,
                   'accounting_version': 2, 'charged': False, 'execution_started_at': None}
        self.state.set('pending', pending)
        self.set_state('activity', 'active')
        try:
            if mode == 'virtual':
                self._activity_job = self.background(self.run_virtual(pending, goal))
            else:
                await self.emit('wake', goal, label='睡前反思' if kind == 'reflection' else '自主活动',
                                target='main', expires=pending['expires'],
                                send_result_to_source=False, uid=uid, meta={'life_activity': uid})
        except BaseException:
            self.finish(pending, 'failed')
            raise
        return True

    async def run_virtual(self, pending, goal):
        outcome = 'done'
        try:
            if pending['source'] == 'autonomous' and self.automatic_pause()['paused']:
                outcome = 'cancelled'
                return
            remaining = pending['expires'] - time.time()
            if remaining <= 0:
                outcome = 'cancelled'
                return
            self.begin_pending_activity(pending, datetime.now(ZONE))
            async with asyncio.timeout(min(remaining, WAKE_TIMEOUT)):
                await self.virtual_wake(goal, timeout=WAKE_TIMEOUT, visible=pending['kind'] != 'reflection',
                                        metadata={'life_activity': pending['uid']})
        except TimeoutError:
            outcome = 'cancelled' if time.time() >= pending['expires'] else 'failed'
        except asyncio.CancelledError:
            outcome = 'cancelled'
            raise
        except Exception as exc:
            outcome = 'failed'
            self.runtime.store.log('warning', self.id, 'life.activity.failed',
                                   data={'error': str(exc)[:300]})
        finally:
            self.finish(pending, outcome)

    def finish(self, pending, outcome):
        current = self.state.get('pending')
        if not current or current['uid'] != pending['uid']:
            return
        if outcome == 'done' and current['kind'] == 'reflection' and not current.get('reflected'):
            outcome = 'unreflected'
        row = {key: current[key] for key in ('uid', 'kind', 'source', 'mode')}
        row.update(at=time.time(), outcome=outcome,
                   plan_title=(current.get('plan') or {}).get('title', ''))
        rows = self.state.get('activities', [])
        self.state.set('activities', (rows + [row])[-200:])
        self.state.set('pending', None)
        data = self.state.get('routine')
        data['energy'] = self.energy(datetime.fromtimestamp(row['at'], ZONE), data)
        data['energy_recovery_since'] = row['at']
        self.state.set('routine', data)
        self.set_state('activity', 'idle')
        if self.runtime.sources_started and self.states.read(self.id + '.activity')['status'] != 'unavailable':
            self.publish_trigger('activity.completed', row)

    def resolve_pending(self):
        pending = self.state.get('pending')
        if not pending:
            self.set_state('activity', 'idle')
            return
        if pending['mode'] == 'virtual':
            if not self._activity_job or self._activity_job.done():
                self.finish(pending, 'cancelled')
            return
        event = self.event_status(pending['uid'])
        status = event['status'] if event else 'missing'
        if status in ('running', 'waiting'):
            return
        if status == 'pending':
            if 'day' not in pending or time.time() >= pending.get('expires', 0):
                self.cancel_wake(pending['uid'])
            else:
                return
        outcome = status if status in ('done', 'failed') else 'cancelled'
        self.finish(pending, outcome)

    async def tick(self):
        self.resolve_pending()
        now = datetime.now(ZONE)
        data = self.sync_routine(now)
        wake, reflection, sleep = routine(now, self.config)
        if (now >= sleep or self.state.get('pending') or not self.config['autonomous_enabled']
                or not self.runtime.config.settings.enabled or not self.runtime.agents.profile('main')['ready']):
            return
        if now >= reflection:
            if data['reflection_day'] != data['day']:
                await self.dispatch(now, 'reflection', 'schedule')
        elif (now.timestamp() >= data['next_activity_at'] and self.conditions_ok()
              and not self.automatic_pause(now.timestamp())['paused']
              and self.state.get('day:' + wake.date().isoformat(), 0) < self.config['daily_limit']):
            await self.dispatch(now, 'free', 'autonomous')

    async def life_loop(self):
        while True:
            try:
                await self.tick()
            except Exception as exc:
                self.runtime.store.log('warning', self.id, 'life.tick.failed',
                                       data={'error': str(exc)[:300]})
            await asyncio.sleep(5)

    def activity_matches(self, invocation, pending):
        if not pending or not invocation:
            return False
        if pending['mode'] == 'virtual':
            declaration = self.runtime.agents.declarations.get(invocation.agent_id, {})
            return (declaration.get('ephemeral') and declaration.get('plugin_id') == self.id
                    and declaration.get('source') == 'main'
                    and invocation.metadata.get('data', {}).get('life_activity') == pending['uid'])
        return invocation.agent_id == 'main' and any(
            event.get('uid') == pending['uid'] and event.get('source') == self.id
            for event in invocation.metadata.get('wake_events', [])
        )

    def wake_context(self, invocation):
        if self.runtime.agents.is_main(invocation.agent_id):
            self.sync_routine(datetime.now(ZONE))
        pending = self.state.get('pending')
        if not self.activity_matches(invocation, pending):
            return
        invocation.metadata['_life_wake_active'] = True
        self.begin_pending_activity(pending, datetime.now(ZONE))

    async def reflect(self, invocation, args):
        pending = self.state.get('pending')
        if (not self.activity_matches(invocation, pending) or pending['kind'] != 'reflection'
                or pending.get('reflected')):
            raise ValueError('仅本次睡前反思可设置次日情绪')
        mood, intensity, note = args.get('mood'), args.get('intensity'), args.get('note', '')
        if not isinstance(mood, str) or not 1 <= len(mood.strip()) <= 40:
            raise ValueError('情绪名称须为 1–40 字')
        if type(intensity) is not int or not 0 <= intensity <= 100:
            raise ValueError('心情分须为 0–100 的整数')
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError('原因最多 500 字')
        day = (datetime.fromisoformat(pending['day']).date() + timedelta(days=1)).isoformat()
        data = self.state.get('routine')
        data.update(next_mood={'day': day, 'name': mood.strip(), 'intensity': intensity, 'note': note},
                    last_reflection=time.time())
        self.state.set('routine', data)
        self.state.set('pending', {**pending, 'reflected': True})
        return {'ok': True, 'next_mood': data['next_mood']}
