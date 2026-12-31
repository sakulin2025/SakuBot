import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sakubot.config import Config
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store
from sakubot.tool_groups import catalog


class OfflineDiscovery(unittest.IsolatedAsyncioTestCase):
    async def test_lifecycle(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=str(root)))
        store = Store(root)
        self.addCleanup(store.db.close)
        runtime = Runtime(Config(), store)
        reg = runtime.registry
        reg.runtime = runtime
        self.addAsyncCleanup(reg.stop)
        await reg.enable('skills')
        api = reg.plugins[0]
        inv = Invocation('run', 'main')
        owner = 'demo@root'
        folder = root / 'plugins' / owner
        skill = folder / 'skills' / 'publish'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: 市场发布助手\ndescription: 投稿插件\n---\nPRIVATE BODY')
        (folder / 'plugin.json').write_text(json.dumps(dict(label='市场发布助手', settings=dict(fields=[
            dict(key='token', label='GitHub 发布令牌', type='secret', required=True)]))))
        (folder / '__init__.py').write_text("""from sakubot.plugin import Plugin, object_schema
class Extension(Plugin):
    name = 'demo'
    def setup(self):
        self.configure({'token': ''}, secrets=('token',))
        self.tool('demo_submit', '投稿', object_schema({}), self.setup)
""")
        async def search():
            return (await api.search(inv, dict(query='市场发布助手', mode='keyword')))['items']
        self.assertIn('github.com/settings/tokens', (await search())[0]['remediation'])
        await reg.enable(owner)
        row = (await search())[0]
        self.assertEqual(row['missing_fields'], ['GitHub 发布令牌'])
        self.assertNotIn('PRIVATE BODY', str(await api.read(inv, dict(id=row['id']))))
        self.assertFalse(catalog(runtime, inv, query='demo_submit')['items'][0]['ready'])
        with self.assertRaises(ValueError):
            reg._tool_for_call('demo_submit', inv)
        with patch.object(runtime.agents, 'visible_plugins', return_value=set()):
            self.assertEqual(await search(), [])
        reg.plugins[-1]._configuration['token'] = 'SECRET_VALUE'
        self.assertTrue((await search())[0].get('available', True))
        self.assertNotIn('SECRET_VALUE', str(store.kv_get('discovery:history')))
        await reg.disable(owner)
        shutil.rmtree(folder)
        self.assertEqual((await search())[0]['state'], 'removed')
        self.assertEqual(catalog(runtime, inv, query='demo_submit')['items'][0]['state'], 'removed')
