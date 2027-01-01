import unittest
from unittest.mock import AsyncMock, Mock, patch

from sakubot.conversation import DeliveryRejected
from tests.plugin_repositories import plugin


class QQHealthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.qq = plugin('qq', 'onebot')
        if not hasattr(self.qq.OneBot, 'probe'):
            self.skipTest('Installed QQ plugin predates health probes')
        owner = Mock()
        owner.settings.backend = 'napcat'
        owner.runtime.store.one.return_value = None
        owner.states.read.return_value = {'status': 'valid', 'value': False}
        self.bot = self.qq.OneBot(owner)
        self.bot.ws = Mock()
        self.bot._call = AsyncMock()

    async def test_offline_rejection_and_recovery(self):
        self.bot.online.set()
        self.bot.plugin.states.read.return_value['value'] = True
        self.bot._call.return_value = {'online': False, 'good': True, 'stat': {}}
        with self.assertRaises(DeliveryRejected):
            await self.bot.action('send_msg', {}, 'test')
        self.bot._call.assert_awaited_once_with('get_status')
        self.bot.runtime.store.execute.assert_not_called()
        self.bot.plugin.states.update.assert_called_once_with('online', False)
        self.assertFalse(self.bot.online.is_set())
        self.bot._call.return_value = {'online': True, 'good': True}
        self.assertTrue(await self.bot.probe())
        self.assertTrue(self.bot.online.is_set())

    async def test_bad_probe(self):
        self.bot._call.side_effect = [TimeoutError(), {}, {'online': True, 'good': False}]
        for _ in range(3):
            self.bot.online.set()
            self.assertFalse(await self.bot.probe())
            self.assertFalse(self.bot.online.is_set())

    async def test_partial_send_never_rejected_as_a_whole(self):
        self.bot.plugin.settings.reply_interval_min = self.bot.plugin.settings.reply_interval_max = 0
        self.bot.action = AsyncMock(side_effect=[{}, DeliveryRejected()])
        with patch.object(plugin('qq', 'reply_split'), 'batches', return_value=[[], []]):
            with self.assertRaises(RuntimeError):
                await self.bot.send('private:1', 'test', 'test')
