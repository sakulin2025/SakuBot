import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from sakubot.control.operations import Operations
from sakubot.control.restart import Restart
from sakubot.store import Store


class RestartHandoffTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.addCleanup(self.store.db.close)
        self.operations = Operations(self.store, 'old')
        ready = Mock(return_value=True)
        self.runtime = NS(store=self.store, config=NS(settings=NS(ready=ready)))
        self.control = NS(runtime=self.runtime, operations=self.operations, boot_id='new')

    def create(self):
        op = self.operations.create('system.restart', {'resume': 'Continue', 'send_result_to_source': False},
                                    context={'resume_conversation_source': 'example.channel'})
        self.operations.update(op['id'], 'restarting')
        return op['id']

    async def test_resume_survives_interrupt_after_wake_was_stored(self):
        identifier = self.create()
        attempts = []

        async def emit(kind, source, prompt, *, uid, meta, send_result_to_source, **kwargs):
            attempts.append(uid)
            self.assertEqual(self.operations.get(identifier)['context']['resume_pending'], True)
            self.assertEqual(meta['resume_conversation_source'], 'example.channel')
            self.assertFalse(send_result_to_source)
            self.store.event(kind, source, prompt, uid=uid, meta=meta)
            if len(attempts) == 1:
                raise RuntimeError('interrupted after insert')

        self.runtime.emit = emit
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            await Restart(self.control).recover()
        await Restart(self.control).recover()
        await Restart(self.control).recover()
        self.assertEqual(self.store.one('SELECT count(*) AS n FROM events')['n'], 1)
        self.assertEqual(len(attempts), 2)
        self.assertTrue(self.operations.get(identifier)['result']['resumed'])

    async def test_manual_restart_recovers_without_wake(self):
        op = self.operations.create('system.restart', {})
        self.operations.update(op['id'], 'restarting')

        async def emit(*args, **kwargs):
            raise AssertionError('manual restart must not emit a wake')

        self.runtime.emit = emit
        await Restart(self.control).recover()
        recovered = self.operations.get(op['id'])
        self.assertEqual(recovered['status'], 'done')
        self.assertEqual(recovered['result']['restarted'], True)
        self.assertFalse(recovered['result']['resumed'])
        self.assertFalse(recovered['result']['resume_pending'])

    def test_manual_restart_accepts_empty_payload(self):
        from sakubot.control.service import Control
        Control.validate('system.restart', {})
        Control.validate('system.restart', {'reason': '应用新依赖'})

    async def test_recovers_old_partially_written_handoff(self):
        identifier = self.create()
        self.operations.update(identifier, 'done', result={'resume_pending': True})

        async def emit(kind, source, prompt, *, uid, meta, **kwargs):
            self.store.event(kind, source, prompt, uid=uid, meta=meta)

        self.runtime.emit = emit
        self.runtime.config.settings.ready.return_value = False
        await Restart(self.control).recover()
        self.assertIsNone(self.store.one('SELECT id FROM events'))
        self.runtime.config.settings.ready.return_value = True
        await Restart(self.control).recover()
        self.assertIsNotNone(self.store.one('SELECT id FROM events'))
        self.assertFalse(self.operations.get(identifier)['result']['resume_pending'])
