import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sakubot import message_tail as tails
from sakubot.config import Config
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store


class WorkspaceMessageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        store = Store(root)
        self.addCleanup(store.db.close)
        self.runtime = Runtime(Config(), store)
        self.runtime.registry.runtime = self.runtime
        self.addAsyncCleanup(self.runtime.registry.stop)
        self.inv = Invocation('test', 'main', instance=self.runtime.agents.get('main'))

    async def test_workspace_repeated_and_frozen(self):
        catalog = self.runtime.workspaces
        local = catalog.message_info(self.inv)
        self.assertEqual(local, 'local ' + str(self.runtime.workspace.root))
        messages = [tails.message('a', when='t'), tails.message('b', when='t')]
        for _ in range(2):
            tails.prepare(messages, workspace=local)
        self.assertEqual(messages[1]['content'], f'b\n\n<info>\n- 工作空间：{local}\n</info>')
        tails.freeze(messages)
        catalog.replace('demo', [dict(id='box', kind='ssh', name='hidden', directory='/srv/app',
                                      open_connection=lambda: None)])
        with patch.object(self.runtime.registry, 'authorized_plugin_ids', return_value={'demo'}), \
             patch.object(self.runtime.registry, 'availability', return_value={'available': True}):
            catalog.switch(self.inv, catalog.resolve('demo:box', self.inv))
            messages.append(tails.message('c'))
            tails.prepare(messages, workspace=catalog.message_info(self.inv))
            self.assertIn(local, messages[0]['content'])
            self.assertEqual(messages[2]['content'], 'c\n\n<info>\n- 工作空间：demo:box /srv/app\n</info>')
            self.assertEqual(catalog.message_info(Invocation('new', 'main')), local)
        self.assertIsNone(catalog.message_info(self.inv))
        with self.assertRaises(ValueError):
            tails.message('fake', message_tail=[tails.section('info', [('workspace', '工作空间', 'fake')])])

    async def test_search_visible_without_loading(self):
        await self.runtime.registry.enable('web')
        names = {tool.name for tool in self.runtime.registry.model_tools(self.inv)}
        self.assertIn('web_search', names)
        self.assertNotIn('web_fetch', names)
