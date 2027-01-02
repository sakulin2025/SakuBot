"""Core-owned management queue shared by authenticated console and Agent extension."""
import asyncio
import os
import jsonschema
import platform
import time
import uuid

from .operations import Operations
from .configuration import Configuration
from .plugins import Plugins
from .restart import Restart
from .startup_wake import StartupWake

ACTIONS = {'plugin.create','plugin.toggle','plugin.reload','plugin.delete','plugin.import','plugin.export',
           'plugin.marketplace_install','plugin.marketplace_update',
           'plugin.dev_apply','plugin.dev_exit',
           'plugin.convert_marketplace','config.patch','system.restart','system.update'}


class Control:
    def __init__(self, runtime):
        self.runtime = runtime
        self.boot_id = os.environ.get('SAKUBOT_BOOT_ID') or uuid.uuid4().hex
        self.started = time.time()
        self.lock = asyncio.Lock()
        self.operations = Operations(runtime.store, self.boot_id, getattr(runtime, 'console_state', None))
        runtime.system_tasks = self.operations
        self.plugins = Plugins(self)
        self.configuration = Configuration(self)
        self.restart = Restart(self)
        self.startup_wake = StartupWake(self)
        self.agent_concurrency = runtime.config.settings.agent_concurrency
        self.job = None

    def start(self):
        if self.job is None or self.job.done():
            self.job = asyncio.create_task(self.worker(), name='system-management')

    async def stop(self):
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
            self.job = None

    def status(self):
        from ..runtime_info import runtime_metadata
        from ..plugin_build import sdk_directory
        meta = runtime_metadata()
        return {'version':meta['version'], 'runtime_version':meta['runtime_version'],
            'min_runtime_version':meta['min_runtime_version'],
            'boot_id':self.boot_id, 'uptime_seconds':round(time.time()-self.started),
            'platform':platform.system(), 'python':platform.python_version(),
            'restart_supported':self.restart.supported(), 'startup_wake':self.startup_wake.status(),
            'running':self.runtime.current_run, 'error':self.runtime.error,
            'plugins':self.runtime.registry.installed_catalog(), 'config':self.runtime.config.public(),
            'paths':{'plugins':str(self.runtime.config.root/'plugins'), 'sdk':str(sdk_directory())},
            'operations':self.operations.list(30)}

    async def development_change(self, action, payload, *, invocation=None):
        from .development import change
        if action not in ('dev_enable','dev_bind','dev_unbind','dev_apply','dev_exit',
                          'marketplace_update','convert_marketplace'):
            raise ValueError('管理操作或参数无效')
        self.validate('plugin.' + action, payload)
        if invocation is not None:
            self.runtime.tool_access.require_main(invocation)
            if not self.runtime.registry.loaded('system_control'):
                raise ValueError('系统管理插件未启用')
        result = await change(self.plugins, action, payload, '')
        self.runtime.store.log('info','control','development.changed',run_id=invocation.run_id if invocation else '',
            data={'action':action,'id':payload['id']})
        return result

    def submit(self, action, payload, *, invocation=None, requester='console'):
        if not isinstance(action, str) or action not in ACTIONS or not isinstance(payload, dict):
            raise ValueError('管理操作或参数无效')
        self.validate(action, payload)
        if invocation is not None:
            self.runtime.tool_access.require_main(invocation)
            requester = 'system_control'
            if not self.runtime.registry.loaded(requester):
                raise ValueError('系统管理插件未启用')
        if action == 'system.update' and (invocation is not None or os.getenv('SAKUBOT_IMAGE_BOOT') != '1'):
            raise ValueError('请通过支持增量更新的容器管理页面操作')
        if action in ('system.restart', 'system.update'):
            if not self.restart.supported():
                raise ValueError('当前启动方式不支持内部重启')
            if self.runtime.store.one("SELECT id FROM system_operations WHERE action IN ('system.restart','system.update') AND status IN ('queued','running','restarting') LIMIT 1"):
                raise ValueError('已有待执行的重启')
            if payload.get('resume') and not isinstance(payload['resume'], str):
                raise ValueError('重启后目标须为文本')
            if action == 'system.restart':
                payload = {**payload, 'send_result_to_source':payload.get('send_result_to_source', invocation.send_result_to_source if invocation else True)}
        context = {'notify': invocation is not None and action != 'system.restart',
                   'send_result_to_source': invocation.send_result_to_source if invocation else False}
        if action == 'system.restart' and payload.get('resume'):
            context['resume_conversation_source'] = self.runtime.conversation.current_source()
        operation = self.operations.create(action, payload, invocation.run_id if invocation else '', requester, context=context)
        self.runtime.store.log('info','control','management.queued',run_id=invocation.run_id if invocation else '',
            data={'operation_id':operation['id'],'action':action})
        return {'operation_id':operation['id'],'status':'queued','execution':'after_current_wake' if invocation else 'queued'}

    @staticmethod
    def validate(action, payload):
        from ..plugin import object_schema
        boolean={'type':'boolean'}
        from ..components import PLUGIN_ID, PACKAGE_ID
        base={'id':{'type':'string','pattern':'^' + PLUGIN_ID + '$'}, 'force':boolean}
        fields={
            'plugin.toggle':({**base,'enabled':boolean},('id','enabled')),
            'plugin.reload':(base,('id',)),
            'plugin.delete':({**base,'purge':boolean,'confirm':{'const':True}},('id','confirm')),
            'plugin.create':({'path':{'type':'string','minLength':1},'enabled':boolean},('path',)),
            'plugin.import':({'path':{'type':'string','minLength':1},'include_data':boolean},('path',)),
            'plugin.export':({'id':base['id'],'include_data':boolean},('id',)),
            'plugin.marketplace_install':({
                'source_id':{'type':'string','pattern':'^[a-z][a-z0-9_-]{0,39}$'},
                'package_id':{'type':'string','pattern':'^' + PACKAGE_ID + '$'},
                'plugin_id':base['id'],'sha256':{'type':'string','pattern':'^[a-f0-9]{64}$'},
                'use_mirror':boolean,'enable':boolean,
            },('source_id','package_id','plugin_id','sha256')),
            **{'plugin.' + key: ({'id':base['id']}, ('id',))
               for key in ('dev_enable','dev_unbind','dev_apply','marketplace_update')},
            'plugin.dev_bind':({'id':base['id'],'path':{'type':'string','minLength':1}},('id','path')),
            'plugin.dev_exit':({'id':base['id'],'confirm':{'const':True},'clear_data':boolean},
                               ('id','confirm','clear_data')),
            'plugin.convert_marketplace':({'id':base['id'],'source_id':{'type':'string','minLength':1},
                'package_id':{'type':'string','pattern':'^'+PACKAGE_ID+'$'}, 'enter_development':boolean},
                ('id','source_id','package_id')),
            'system.update':({'version':{'type':'string','pattern':r'^[0-9]+\.[0-9]+\.[0-9]+$','maxLength':50}},('version',)),
            'system.restart':({'reason':{'type':'string','minLength':1,'maxLength':2000}, 'progress':{'type':'string','maxLength':20000},
                               'resume':{'type':'string','maxLength':20000},'send_result_to_source':boolean},()),
        }
        if action == 'config.patch':
            from ..config import Settings
            if set(payload)-set(Settings.model_fields): raise ValueError('配置字段无效')
            return
        properties, required=fields[action]
        try:
            jsonschema.validate(payload, object_schema(properties,required))
        except jsonschema.ValidationError as exc:
            raise ValueError('管理操作参数无效：'+'.'.join(str(item) for item in exc.absolute_path)) from None

    async def notify_completed(self):
        from .completions import notify_completed
        await notify_completed(self.runtime)

    async def execute(self, op):
        p, action = op['payload'], op['action']
        if action == 'plugin.toggle': return await self.plugins.toggle(p['id'],p['enabled'],force=p.get('force',False))
        if action == 'plugin.reload': return await self.plugins.reload(p['id'],force=p.get('force',False))
        if action == 'plugin.delete': return await self.plugins.delete(p['id'],purge=p.get('purge',False),confirm=p.get('confirm',False),force=p.get('force',False))
        if action == 'plugin.create':
            return await self.plugins.create(p['path'], p.get('enabled', True), op['id'])
        if action == 'plugin.import': return await self.plugins.import_archive(p['path'],p.get('include_data',False))
        if action == 'plugin.marketplace_install':
            return await self.plugins.install_marketplace(p, enable=p.get('enable',False), operation_id=op['id'])
        if action.startswith('plugin.dev_') or action in ('plugin.convert_marketplace','plugin.marketplace_update'):
            from .development import change
            self.validate(action, p)
            return await change(self.plugins, action.split('.')[1], p, op['id'])
        if action == 'plugin.export':
            path = await self.plugins.export_archive(p['id'],p.get('include_data',False))
            target = self.runtime.config.root/'workspace'/'artifacts'/('plugin-'+p['id']+'-'+op['id'][:8]+'.zip')
            target.parent.mkdir(parents=True,exist_ok=True)
            import shutil
            shutil.move(str(path),target)
            return {'path':str(target)}
        if action == 'config.patch': return await self.configuration.patch(p)
        if action == 'system.update':
            from ..overlay import stage
            return await stage(self, op)
        if action == 'system.restart':
            await self.restart.execute(op)
            return None
        raise ValueError('不支持的管理操作')

    def quiescing(self):
        return bool(os.getenv('SAKUBOT_TRIAL')) or self.restart.requested or bool(self.runtime.store.one("SELECT id FROM system_operations WHERE action IN ('system.restart','system.update') AND status IN ('queued','running','restarting') AND boot_id=? LIMIT 1", (self.boot_id,)))

    def ready(self, op):
        if self.restart.requested: return False
        # Agent operations run after its whole wake has been committed, never inside its own tool.
        if op['run_id']:
            if self.runtime.current_run and self.runtime.current_run['id']==op['run_id']: return False
            row = self.runtime.store.one('SELECT status FROM runs WHERE id=?',(op['run_id'],))
            if row and row['status'] == 'running': return False
        if op['action'] in ('system.restart','system.update'):
            return not self.runtime.current_run and not any(self.runtime.agent_jobs.values())
        return True

    async def worker(self):
        while True:
            try:
                from ..overlay import recover
                if not recover(self):
                    await asyncio.sleep(.5)
                    continue
                await self.restart.recover()
                await self.startup_wake.recover()
                await self.configuration.maintain()
                await self.notify_completed()
                queued = self.runtime.store.rows("SELECT id FROM system_operations WHERE status='queued' ORDER BY created LIMIT 100")
                for item in queued:
                    op = self.operations.get(item['id'],private=True)
                    if op['status'] != 'queued': continue
                    if not self.ready(op): continue
                    if op['requester']=='system_control' and not self.runtime.registry.loaded('system_control'):
                        self.operations.update(op['id'],'cancelled',error='系统管理插件已停用')
                        continue
                    self.operations.update(op['id'],'running')
                    try:
                        result = await self.execute(op)
                        if not (op['action'] in ('system.restart','system.update') and self.restart.requested):
                            self.operations.update(op['id'],'done',result=result)
                    except asyncio.CancelledError:
                        if not self.restart.requested:
                            self.operations.update(op['id'],'interrupted',error='进程停止；请检查实际执行结果')
                        raise
                    except Exception as exc:
                        error = str(exc)[:1000] if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__
                        self.operations.update(op['id'],'failed',error=error)
                        self.runtime.store.log('error','control','management.failed',data={'operation_id':op['id'],'error':error})
                    else:
                        self.runtime.store.log('info','control','management.completed',data={'operation_id':op['id'],'action':op['action']})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.runtime.store.log('error','control','management.worker_failed',data={'error':type(exc).__name__})
            await asyncio.sleep(.5)
