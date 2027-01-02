import importlib.metadata
import sys
import zipfile
from sakubot import plugin_dependencies as deps
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sakubot.config import Config
from sakubot.runtime import Runtime
from sakubot.store import Store


class SystemControlPluginToolsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, SAKUBOT_DATA=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(directory.name)
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(Config(), self.store)
        self.runtime.model = SimpleNamespace(settings=self.runtime.config.settings)
        self.runtime.registry.runtime = self.runtime
        await self.runtime.registry.enable('system_control')

    async def test_system_plugins_actions_schema_docs_and_dispatch(self):
        actions = ['list', 'scan', 'enable', 'disable', 'reload', 'delete',
                   'create', 'import', 'export', 'dev_status','dev_enable','dev_bind','dev_unbind','dev_apply','dev_exit',
                   'marketplace_candidates','convert_marketplace','marketplace_update']
        tool = self.runtime.registry.tools['system_plugins']
        self.assertNotIn('plugin_project', self.runtime.registry.tools)
        self.assertEqual(tool.exposure, 'internal')
        self.assertEqual(tool.audience, 'main')
        self.assertEqual(tool.parameters['properties']['action']['enum'], actions)
        for name in ('path','enabled','clear_data','package_id','source_id','include_data','enter_development', 'force', 'confirm', 'purge'):
            self.assertIn(name, tool.parameters['properties'])

        record = self.runtime.skills.read('system_control.system-control')
        self.assertEqual(record['functions']['system_plugins']['parameters'], tool.parameters)
        self.assertIn('dev_apply', record['body'])
        self.assertIn('dev_exit', record['body'])
        self.assertIn('include_data', record['body'])
        skill_doc = json.loads(self.runtime.skills.read_file(
            'system_control.system-control', 'references/operations.json', limit=500)['content'])
        tool_doc = json.loads((Path(__file__).resolve().parents[1] / 'sakubot/system/system_control/'
                               'tool_documentation.json').read_text(encoding='utf-8'))
        self.assertEqual(skill_doc['system_plugins'], tool_doc['system_plugins'])
        self.assertEqual(list(skill_doc['system_plugins']['actions']), actions)

    async def test_runtime_namespace_and_webhook(self):
        import shutil
        from tests.plugin_repositories import repository
        from sakubot.automation.documentation import tool_documentation
        owner = 'mattermost@alice'
        shutil.copytree(repository('mattermost'), self.root / 'plugins' / owner,
                        ignore=shutil.ignore_patterns('.git', 'node_modules', 'dist', '__pycache__'))
        await self.runtime.registry.enable(owner)
        plugin = next(p for p in self.runtime.registry.plugins if p.id == owner)
        plugin.config['slash_base_url'] = 'https://example.invalid/base/'
        hook = await plugin.webhooks.manage(None, {'action':'create','name':'test'})
        endpoint = self.runtime.apis.catalog.get(owner + ':custom-' + hook['id'])
        self.assertEqual(hook['source'], owner + '.webhook.' + hook['id'])
        self.assertEqual(endpoint['source'], hook['source'])
        self.assertEqual(hook['url'], 'https://example.invalid/base' + endpoint['aliases'][0])
        self.assertEqual(plugin.commands.callback_url, 'https://example.invalid/base/hooks/' + owner + '/slash')
        self.assertIn(owner + '.webhook.*', self.runtime.scripts.sources.resolve(hook['source'])['id_description'])
        tool = self.runtime.registry.tools['mattermost_webhook']
        self.assertIn(owner + '.webhook.', tool.description)
        self.assertIn(owner + '.webhook.', str(tool_documentation(self.runtime, tool)))
        skill = owner + '.mattermost'
        self.assertIn(skill, self.runtime.skills.read(skill)['body'])
        self.assertIn(owner + '.webhook.*', self.runtime.skills.read_file(skill, 'references/webhooks.md')['content'])
        await self.runtime.registry.disable(owner)

    def test_source_boundaries(self):
        from sakubot.control.development import source_path
        source = self.root/'workspace/demo'
        source.mkdir(parents=True, exist_ok=True)
        (source/'__init__.py').touch()
        (source/'plugin.json').write_text('{}')
        link = source.parent/'escape'
        link.symlink_to(self.root)
        for path in ('demo',source/'../demo',link,self.root/'plugins',self.root/'plugin_data'):
            with self.assertRaises(ValueError):
                source_path(self.root,path)
        self.assertEqual(source_path(self.root,source),source)
        (source/'bad').symlink_to(self.root)
        with self.assertRaises(ValueError):
            source_path(self.root,source)

    async def test_create_from_source(self):
        from sakubot.control.development import status
        from sakubot.plugin_build import load_sources
        control = self.runtime.control
        plugin = next(p for p in self.runtime.registry.plugins if p.id == 'system_control')
        source = self.root / 'workspace/project'
        source.mkdir(parents=True)
        entry = source / '__init__.py'
        manifest = source / 'plugin.json'

        async def create(**options):
            receipt = await plugin.plugins_tool(None, {'action':'create', 'path':str(source), **options})
            self.assertEqual(receipt['status'], 'queued')
            return await control.execute(control.operations.get(receipt['operation_id'], private=True))

        with self.assertRaises(ValueError):
            await create(enabled='false')
        for name, enabled in [('demo', True), ('offline', False)]:
            manifest.write_text(json.dumps({'name':name}))
            entry.write_text(f'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name="{name}"\n    def setup(self): pass\n')
            result = await create(**({} if enabled else {'enabled':False}))
            self.assertEqual(result['name'], name)
            self.assertEqual(result['enabled'], enabled)
            self.assertEqual(self.runtime.registry.loaded(name), enabled)
            self.assertEqual(name in self.runtime.config.settings.plugins, enabled)
            info = await status(self.runtime, name)
            self.assertTrue(info['development'])
            self.assertEqual(info['path'], str(source))
            self.assertFalse(info['changed'])
            entry.write_text('# modified')
            self.assertTrue((await status(self.runtime, name))['changed'])
            with self.assertRaisesRegex(ValueError, '同名'):
                await create()
            self.assertIn('class Extension', (self.root / 'plugins' / name / '__init__.py').read_text())

        manifest.write_text('{"name":"broken"}')
        entry.write_text('def invalid(')
        with self.assertRaisesRegex(ValueError, '语法错误'):
            await create()
        entry.write_text('raise RuntimeError("failed setup")')
        with self.assertRaises(Exception):
            await create()
        self.assertFalse((self.root / 'plugins/broken').exists())
        self.assertNotIn('broken', load_sources(self.store))
        self.assertNotIn('broken', self.runtime.config.settings.plugins)
        self.assertTrue(entry.exists())

    async def test_apply_status_build_and_local_exit(self):
        from sakubot.control.development import status, is_immediate
        from sakubot.plugin_build import load_sources
        control = self.runtime.control

        async def run(action, **payload):
            body = {'id':'demo', **payload}
            if is_immediate(self.runtime, action, body):
                return await control.development_change(action, body)
            op = control.submit('plugin.' + action, body)
            return await control.execute(control.operations.get(op['operation_id'], private=True))

        source = self.root / 'workspace/demo'
        dest = self.root / 'plugins/demo'
        for folder in (dest,source):
            folder.mkdir(parents=True)
            (folder / '__init__.py').write_text('from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name="demo"\n    def setup(self): pass\n')
            (folder / 'plugin.json').write_text('{"name":"demo"}')
        await self.runtime.registry.enable('demo')
        await run('dev_enable')
        await run('dev_bind', path=str(source))
        (source/'web').mkdir()
        (source/'web/index.html').write_text('test')
        (source/'plugin.json').write_text('{"name":"demo","web":{"build":"sdk"}}')
        self.assertTrue((await status(self.runtime,'demo'))['changed'])
        with patch('sakubot.plugin_build.build_page', side_effect=ValueError('build failed')):
            with self.assertRaisesRegex(ValueError,'build failed'):
                await run('dev_apply')
        self.assertFalse((dest/'web').exists())

        async def build(path,log):
            (path/'dist').mkdir()
            (path/'dist/index.html').write_text('ready')
        with patch('sakubot.plugin_build.build_page', side_effect=build):
            await run('dev_apply')
            self.assertFalse((await status(self.runtime,'demo'))['changed'])
            self.assertTrue(self.runtime.registry.loaded('demo'))
            (source/'__init__.py').write_text('raise ValueError("activation failed")')
            before = load_sources(self.store)
            with self.assertRaisesRegex(ValueError,'activation failed'):
                await run('dev_apply')
            self.assertEqual(before,load_sources(self.store))
            self.assertTrue(self.runtime.registry.loaded('demo'))
        await run('dev_exit',confirm=True,clear_data=False)
        self.assertEqual((dest/'web/dist/index.html').read_text(),'ready')
        self.assertNotIn('path',load_sources(self.store)['demo'])
        self.assertEqual(self.store.one("SELECT count(*) AS count FROM system_operations WHERE action IN ('plugin.dev_enable','plugin.dev_bind','plugin.dev_unbind','plugin.dev_exit')")['count'], 0)
        await self.runtime.registry.disable('demo')

    def test_recover_interrupted_exit(self):
        from sakubot.control.development import begin_exit, recover_exit
        from sakubot.plugin_build import save_sources, load_sources
        name = 'demo@alice'
        program = self.root/'plugins'/name
        program.mkdir(parents=True)
        (program/'__init__.py').write_text('old')
        data = self.root/'plugin_data'/name
        data.mkdir(parents=True)
        (data/'config.json').write_text('{}')
        stage = self.root/'temp/development-example'
        stage.mkdir(parents=True)
        self.store.kv_set(name+':value',42)
        save_sources(self.store,{name:{'development':True}})
        begin_exit(self.root,self.store,name,stage,program,True)
        program.rename(stage/'old')
        data.rename(stage/'data')
        self.store.execute("DELETE FROM kv WHERE key=?", (name+':value',))
        recover_exit(self.root,self.store)
        recover_exit(self.root,self.store)
        self.assertEqual((program/'__init__.py').read_text(),'old')
        self.assertTrue((data/'config.json').is_file())
        self.assertTrue(load_sources(self.store)[name]['development'])
        self.assertEqual(self.store.kv_get(name+':value'),42)

    def test_migrate_unbound_legacy(self):
        from sakubot import preinstalled
        from sakubot.plugin_build import load_sources
        old = 'control:plugin-git-sources'
        self.store.kv_set(old, {'demo':{'url':'https://github.com/alice/sbp-demo.git','ref':'main'},
                                 'other':{'active':'dev','url':'file:///other','dev':{'ref':'local'}}})
        preinstalled.bootstrap(self.runtime.config,self.store)
        self.assertEqual(load_sources(self.store),{'demo':{},'other':{'development':True}})
        self.assertIsNone(self.store.kv_get(old))

    def wheel(self, name, version='1', requires=''):
        deps.BUNDLED.mkdir(exist_ok=True)
        info = f'{name}-{version}.dist-info'
        with zipfile.ZipFile(deps.BUNDLED / f'{name}-{version}-py3-none-any.whl', 'w') as bundle:
            bundle.writestr(name + '.py', f'version = {version!r}')
            bundle.writestr(info + '/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            bundle.writestr(info + '/METADATA', f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}\n')
            bundle.writestr(info + '/RECORD', ''.join(f'{file},,\n' for file in bundle.namelist()))


    async def test_dependency_upgrade_rollback_and_cleanup(self):
        self.enterContext(patch.dict(os.environ, PIP_NO_INDEX='1'))
        self.enterContext(patch.object(deps,'BUNDLED',self.root/'wheels'))
        for path in deps.paths(self.root):
            self.addCleanup(lambda p=path: sys.path.remove(p) if p in sys.path else None)
        self.wheel('saku_dep')
        self.wheel('saku_dep','2')
        self.addCleanup(sys.modules.pop,'saku_dep',None)
        source = self.root/'workspace/dep_example'
        running = self.root/'plugins/dep_example'
        code = 'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name="dep_example"\n    def setup(self): pass\n'
        for folder in (source,running):
            folder.mkdir(parents=True)
            (folder/'plugin.json').write_text('{"name":"dep_example"}')
            (folder/'__init__.py').write_text(code)
        control = self.runtime.control
        from sakubot.control.development import is_immediate

        async def run(action, **kwargs):
            body = dict(id='dep_example', **kwargs)
            if is_immediate(self.runtime, action, body):
                return await control.development_change(action, body)
            receipt = control.submit('plugin.'+action,body)
            return await control.execute(control.operations.get(receipt['operation_id'],private=True))

        await self.runtime.registry.enable('dep_example')
        await run('dev_enable')
        await run('dev_bind',path=str(source))
        requirements = source/'requirements.txt'
        requirements.write_text('example @ https://example.invalid/pkg.whl')
        with self.assertRaisesRegex(ValueError,'URL'):
            await run('dev_apply')
        requirements.write_text('saku-dep==1')
        await run('dev_apply')
        self.assertEqual(importlib.import_module('saku_dep').version,'1')
        requirements.write_text('saku-dep==2')
        (source/'__init__.py').write_text('raise ValueError("bad activation")')
        with self.assertRaisesRegex(ValueError,'bad activation'):
            await run('dev_apply')
        self.assertEqual(importlib.metadata.version('saku-dep'),'1')
        (source/'__init__.py').write_text(code)
        await run('dev_apply')
        self.assertEqual(importlib.import_module('saku_dep').version,'2')
        await run('delete',confirm=True)
        self.assertFalse((self.root/'plugin_dependencies/.managed').exists())
