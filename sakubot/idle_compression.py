"""One context-maintenance opportunity per completed main-conversation run."""
import asyncio
import random
import time


class IdleCompression:
    key = 'compression:idle'

    def __init__(self, runtime):
        self.runtime = runtime
        self.record = runtime.store.kv_get(self.key, {})

    def save(self):
        self.runtime.store.kv_set(self.key, self.record)

    def notify(self):
        self.runtime.main_activity.changed.set()

    def wake_arrived(self):
        current = self.runtime.current_run or {}
        if current.get('compression_trigger') == 'idle' and not current.get('_compression_committed'):
            job = self.runtime.compression.manual_job
            if job and not job.done():
                job.cancel()
        self.notify()

    def refresh(self):
        activity = self.runtime.main_activity.snapshot()
        if activity['active_run_id'] or activity['finished_at'] is None:
            return
        settings = self.runtime.config.settings
        interval = [settings.compression_idle_min_minutes, settings.compression_idle_max_minutes]
        policy = [settings.compression_enabled, settings.compression_idle_threshold]
        if (self.record.get('revision') != activity['revision']
                or self.record.get('interval') != interval):
            self.record = {
                'revision': activity['revision'], 'interval': interval, 'policy': policy,
                'due_at': activity['finished_at'] + random.uniform(*interval) * 60,
                'attempted': False, 'outcome': None,
            }
            self.save()
        elif self.record.get('policy') != policy:
            self.record.update(policy=policy, attempted=False)
            self.save()

    def eligible(self):
        runtime = self.runtime
        activity = runtime.main_activity
        if (activity.record['active_run_id'] or runtime.current_run or runtime.main_stopping
                or not runtime.config.settings.ready() or runtime.control.quiescing()
                or not runtime.config.settings.compression_enabled or activity.has_pending()):
            return False
        instance = runtime.agents.get('main')
        return not instance.busy and not instance.resetting

    def completed(self, status):
        self.record['outcome'] = status
        self.save()
        self.notify()

    async def run(self):
        changed = self.runtime.main_activity.changed
        while True:
            changed.clear()
            delay = 60
            try:
                self.refresh()
                due = self.record.get('due_at')
                if due is not None and not self.record.get('attempted'):
                    remaining = due - time.time()
                    if remaining > 0:
                        delay = min(remaining, 60)
                    elif self.eligible():
                        from .context_maintenance import begin
                        self.record.update(attempted=True, outcome='checking')
                        self.save()
                        try:
                            result = begin(self.runtime, trigger='idle')
                            self.completed(result['status'])
                        except (ValueError, RuntimeError) as exc:
                            self.completed('skipped')
                            self.runtime.store.log('info', 'agents', 'context.idle_compression.skipped',
                                                   data={'reason': str(exc)[:300]})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.runtime.store.log('error', 'agents', 'context.idle_compression.scheduler_failed',
                                       data={'error': type(exc).__name__})
            try:
                await asyncio.wait_for(changed.wait(), delay)
            except asyncio.TimeoutError:
                pass
