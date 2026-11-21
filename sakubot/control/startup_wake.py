"""One-shot main Agent wake after the next SakuBot worker start."""

import time
import uuid


KEY = 'control:startup-wake'


class StartupWake:
    def __init__(self, control):
        self.control = control
        self.runtime = control.runtime
        self.store = self.runtime.store

    @staticmethod
    def _uid(reservation):
        return 'system-startup-wake:' + reservation['id']

    def _queued_event(self, reservation):
        return self.store.one('SELECT id FROM events WHERE uid=?', (self._uid(reservation),))

    def _clear(self, reservation):
        self.store.execute("DELETE FROM kv WHERE key=? AND json_extract(value,'$.id')=?",
                           (KEY, reservation['id']))

    def _describe(self, reservation):
        if not reservation:
            return {'pending': False, 'state': 'none'}
        event = self._queued_event(reservation)
        state = 'waiting_for_boot' if reservation['boot_id'] == self.control.boot_id else 'waiting_for_agent'
        return {
            'pending': event is None,
            'state': 'queued' if event else state,
            'reservation_id': reservation['id'],
            'scheduled_at': reservation['scheduled_at'],
            'boot_id': reservation['boot_id'],
            'send_result_to_source': reservation['send_result_to_source'],
            **({'conversation_source': reservation['conversation_source']} if 'conversation_source' in reservation else {}),
            **({'event_id': event['id']} if event else {}),
        }

    def status(self):
        return self._describe(self.store.kv_get(KEY))

    def schedule(self, prompt, *, send_result_to_source):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000:
            raise ValueError('下次启动唤醒任务须为 1 到 20000 字符的非空文本')
        if type(send_result_to_source) is not bool:
            raise ValueError('结果投递设置须为布尔值')
        if self.status()['pending']:
            raise ValueError('已有下次启动唤醒预约，请先取消')
        reservation = {'id': uuid.uuid4().hex, 'boot_id': self.control.boot_id,
                       'scheduled_at': time.time(), 'prompt': prompt.strip(),
                       'conversation_source': self.runtime.conversation.current_source(),
                       'send_result_to_source': send_result_to_source}
        self.store.kv_set(KEY, reservation)
        return self._describe(reservation)

    def cancel(self):
        reservation = self.store.kv_get(KEY)
        status = self._describe(reservation)
        if not status['pending']:
            return {**status, 'cancelled': False}
        self._clear(reservation)
        return {**status, 'pending': False, 'state': 'none', 'cancelled': True}

    async def recover(self):
        reservation = self.store.kv_get(KEY)
        if not reservation or reservation['boot_id'] == self.control.boot_id:
            return
        if self._queued_event(reservation):
            self._clear(reservation)
            return
        job = self.runtime.main_job
        if not self.runtime.config.settings.ready() or job is None or job.done():
            return
        await self.runtime.emit(
            'wake', 'system_control',
            reservation['prompt'],
            uid=self._uid(reservation),
            wake_details='SakuBot 已启动，本次是预约任务。请先检查当前实际状态。结果不明确的操作需要核实，且无需重新预约。',
            meta={'startup_wake': True, 'startup_wake_reservation_id': reservation['id'],
                  'resume_conversation_source': reservation.get('conversation_source', '')},
            send_result_to_source=reservation['send_result_to_source'],
        )
        self._clear(reservation)
