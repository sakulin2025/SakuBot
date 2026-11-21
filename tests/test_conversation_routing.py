import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from sakubot.conversation import Conversation
from sakubot.store import Store


class ConversationRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name))
        self.addCleanup(store.db.close)
        self.runtime = SimpleNamespace(store=store, registry=SimpleNamespace(),
                                       current_run=None, live=Mock())
        self.conversation = Conversation(self.runtime)
        self.addAsyncCleanup(self.conversation.stop)
        self.blocked = asyncio.Event()
        self.release = asyncio.Event()
        self.addCleanup(self.release.set)
        self.received = []

        def receiver(source):
            async def receive(packet):
                if packet['text'] == 'hold':
                    self.blocked.set()
                    await self.release.wait()
                self.received.append((source, packet['text'], packet['reply_context']))
            return receive

        for name in ('alpha', 'bravo'):
            self.conversation.declare('chat', name, name, {'text': receiver('chat.' + name)})

    def activate(self, identifier, source, root):
        self.runtime.current_run = {'id': identifier}
        self.conversation.select(source)
        position = {'source_id': source, 'context': {'root_id': root}}
        self.runtime.current_run['_reply_location'] = position
        return position

    async def hold_first_delivery(self):
        position = self.activate('first', 'chat.alpha', 'root-a')
        self.conversation.publish('text', response_id='blocker', run_id='first', text='hold')
        await asyncio.wait_for(self.blocked.wait(), 1)
        self.conversation.publish('text', response_id='queued', run_id='first', text='queued')
        return position

    async def flush(self):
        self.release.set()
        for source in self.conversation.sources.values():
            await asyncio.wait_for(source['queue'].join(), 1)

    async def test_later_wake_cannot_redirect_previous_run(self):
        await self.hold_first_delivery()
        self.activate('second', 'chat.bravo', 'root-b')
        self.conversation.publish('text', response_id='second', run_id='second', text='second')
        await self.flush()
        self.assertCountEqual(self.received, [
            ('chat.alpha', 'hold', {'root_id': 'root-a'}),
            ('chat.alpha', 'queued', {'root_id': 'root-a'}),
            ('chat.bravo', 'second', {'root_id': 'root-b'}),
        ])

    async def test_originating_run_can_move_queued_output_to_new_source(self):
        position = await self.hold_first_delivery()
        self.conversation.select('chat.bravo')
        position['context'] = {'root_id': 'root-b'}
        self.activate('second', 'chat.alpha', 'new-root-a')
        await self.flush()
        self.assertEqual(self.received, [
            ('chat.alpha', 'hold', {'root_id': 'root-a'}),
            ('chat.bravo', 'queued', {'root_id': 'root-b'}),
        ])

    async def test_originating_run_can_move_queued_output_to_new_thread(self):
        position = await self.hold_first_delivery()
        position['context'] = {'root_id': 'next-root-a'}
        await self.flush()
        self.assertEqual(self.received[-1], ('chat.alpha', 'queued', {'root_id': 'next-root-a'}))

    async def test_unavailable_route_never_redirects_to_another_source(self):
        position = await self.hold_first_delivery()
        position.update(source_id='chat.missing', context={})
        self.activate('second', 'chat.bravo', 'root-b')
        await self.flush()
        self.assertEqual(self.received, [('chat.alpha', 'hold', {'root_id': 'root-a'})])
        failed = self.runtime.store.one("SELECT status FROM deliveries WHERE target='chat.missing'")
        self.assertEqual(failed['status'], 'unavailable')
