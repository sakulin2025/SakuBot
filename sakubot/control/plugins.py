"""Plugin lifecycle transactions without HTTP or Agent-specific dependencies."""
import asyncio
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from ..marketplace_package import stage_release
from .. import plugin_build, preinstalled, plugin_dependencies
from ..components import builtin, canonical, required, plugin_conflict
from ..plugin_build import load_sources, save_sources, prepare_program
from ..plugin_packages import export_package, install_archive, program_path, tree_version


class Plugins:
    def __init__(self, control):
        self.control, self.runtime = control, control.runtime

    def scan(self):
        rows = self.runtime.registry.installed_catalog()
        current = {}
        for row in rows:
            try:
                path = self.path(row['name'])
                row['version_hash'] = tree_version(path)
            except (OSError, ValueError):
                row['version_hash'] = ''
            current[row['name']] = row['version_hash']
        previous = self.runtime.store.kv_get('control:plugin_inventory', {})
        self.runtime.store.kv_set('control:plugin_inventory', current)
        return {'plugins': rows, 'added': [key for key in current if key not in previous],
                'changed': [key for key in current if key in previous and current[key] != previous[key]],
                'removed': [key for key in previous if key not in current]}

    def path(self, identifier):
        from ..components import SYSTEM_ROOT, BUILTIN_ROOT
        if required(identifier):
            return SYSTEM_ROOT / identifier
        if (BUILTIN_ROOT / identifier / '__init__.py').is_file():
            return BUILTIN_ROOT / identifier
        return program_path(self.runtime.config.root, identifier)

    def busy(self, identifier):
        registry = self.runtime.registry
        tools = [task for task in registry.inflight.get(identifier, set()) if not task.done()]
        agents = [task for instance in self.runtime.agents.instances.values()
                  for task, owner in instance.tasks.items()
                  if not task.done() and (owner == identifier or instance.id.startswith(identifier + ':'))]
        return len(set(tools + agents))

    async def idle(self, identifier, force=False):
        if force:
            return
        deadline = asyncio.get_running_loop().time() + 300
        while self.busy(identifier):
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError('插件仍有任务运行，未执行变更；可等待结束或显式强制操作')
            await asyncio.sleep(.25)

    async def toggle(self, identifier, enabled, *, force=False):
        async with self.control.lock:
            if enabled is True and not builtin(canonical(identifier)):
                program_path(self.runtime.config.root, identifier)
                async with plugin_dependencies.change(self.runtime.config.root):
                    return await self._toggle(identifier, enabled, force=force)
            return await self._toggle(identifier, enabled, force=force)

    async def _toggle(self, identifier, enabled, *, force=False):
        identifier = canonical(identifier)
        if type(enabled) is not bool:
            raise ValueError('插件状态无效')
        if required(identifier):
            if not enabled:
                raise ValueError('基础能力不能停用')
            return {'name': identifier, 'enabled': True}
        if not any(row['name'] == identifier for row in self.runtime.registry.installed_catalog()):
            raise ValueError('未发现插件，请先扫描或导入')
        present = self.runtime.registry.loaded(identifier)
        settings = self.runtime.config.settings.model_copy(deep=True)
        if not enabled:
            await self.idle(identifier, force)
        try:
            if enabled:
                await self.runtime.registry.enable(identifier, start=self.runtime.sources_started)
                if identifier not in settings.plugins:
                    settings.plugins.append(identifier)
            else:
                await self.runtime.registry.disable(identifier)
                settings.plugins = [name for name in settings.plugins if name != identifier]
            self.runtime.config.save(settings)
            self.runtime.model.settings = settings
        except BaseException:
            if enabled and not present:
                await self.runtime.registry.disable(identifier)
            elif not enabled and present:
                await self.runtime.registry.enable(identifier, start=self.runtime.sources_started)
            raise
        return {'name': identifier, 'enabled': enabled}

    async def reload(self, identifier, *, force=False):
        async with self.control.lock:
            if required(identifier):
                raise ValueError('基础能力由系统管理；需要时重启系统')
            if not self.runtime.registry.loaded(identifier):
                raise ValueError('插件未启用')
            await self.idle(identifier, force)
            try:
                await self.runtime.registry.reload(identifier)
            except Exception:
                self.runtime.registry.errors[identifier] = '重载失败，请修复代码后重试'
                raise RuntimeError(self.runtime.registry.errors[identifier]) from None
            return {'name': identifier, 'reloaded': True}

    async def delete(self, identifier, *, purge=False, confirm=False, force=False):
        if confirm is not True:
            raise ValueError('请确认删除插件')
        async with self.control.lock:
            program = program_path(self.runtime.config.root, identifier)
            await self.idle(identifier, force)

            async def stop():
                from ..discovery import snapshot
                snapshot(self.runtime, identifier, program)
                await self._toggle(identifier, False, force=force)

            async with plugin_dependencies.change(self.runtime.config.root, identifier, online=False,
                                                  before_swap=stop):
                if program.is_dir():
                    shutil.rmtree(program)
                else:
                    program.unlink()
                    program.with_suffix('.json').unlink(missing_ok=True)
            store = self.runtime.store
            sources = load_sources(store)
            if identifier in sources:
                sources.pop(identifier, None)
                save_sources(store, sources)
            state = store.kv_get(preinstalled.KEY, {})
            if identifier in state.get('ids', []):
                state['ids'].remove(identifier)
                store.kv_set(preinstalled.KEY, state)
            if purge:
                folder = self.runtime.config.root / 'plugin_data' / identifier
                if folder.is_symlink():
                    folder.unlink()
                elif folder.exists():
                    shutil.rmtree(folder)
                for prefix in (identifier + ':', 'agent:history:' + identifier + ':', 'agent:pending:' + identifier + ':'):
                    store.execute('DELETE FROM kv WHERE substr(key,1,?)=?', (len(prefix), prefix))
            store.execute("UPDATE events SET status='cancelled',meta=json_set(meta,'$.exclude_context',json('true')) WHERE source=? AND status='pending' AND kind='wake'", (identifier,))
            self.runtime.registry.errors.pop(identifier, None)
            store.log('warning', identifier, 'plugin.deleted', data={'purge': purge})
            return {'deleted': identifier, 'data_removed': purge}

    async def install_marketplace(self, marketplace, enable=False, operation_id=''):
        async with self.control.lock:
            release = await self.runtime.marketplace.resolve_plugin_update(marketplace)
            if marketplace['sha256'] != release['sha256']:
                raise ValueError('安装包已变化，请刷新市场后重试')
            marketplace = release['marketplace']
            root = self.runtime.config.root
            name = marketplace['plugin_id']
            if plugin_conflict(root, name, sources=load_sources(self.runtime.store)):
                raise ValueError('同名插件已存在')
            staging_root = root / 'temp'
            staging_root.mkdir(parents=True, exist_ok=True)
            if operation_id:
                self.control.operations.progress(operation_id, 15, '下载插件')
            with tempfile.TemporaryDirectory(dir=staging_root, prefix='market-') as tmp:
                stage = Path(tmp)
                await stage_release(stage, release, marketplace['plugin_id'])
                prepared = await prepare_program(stage / 'repo', stage / 'program', expected_name=name)
                record = {'marketplace': marketplace, 'sha256': release['sha256']}
                return await self._install(stage, prepared, record, enable, operation_id)

    async def create(self, path, enabled, operation_id):
        from .development import source_path
        async with self.control.lock:
            root = self.runtime.config.root
            operations = self.control.operations
            operations.progress(operation_id, 10, '校验插件源码目录')
            source = await asyncio.to_thread(source_path, root, path)
            checked = await asyncio.to_thread(plugin_build.validate_package, source)
            name = checked['name']
            if plugin_conflict(root, name, sources=load_sources(self.runtime.store)):
                raise ValueError('同名插件已存在')
            directory = root / 'temp'
            directory.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=directory, prefix='create-') as tmp:
                stage = Path(tmp)
                operations.progress(operation_id, 35, '编译插件页面')
                prepared = await prepare_program(source, stage / 'program', expected_name=name,
                    development=True, log=lambda msg: operations.log(operation_id, msg))
                record = {'development': True, 'path': str(source),
                          'fingerprint': prepared['fingerprint'], 'applied_at': time.time()}
                return await self._install(stage, prepared, record, enabled, operation_id)

    async def _install(self, stage, prepared, record, enable, operation_id):
        root, store = self.runtime.config.root, self.runtime.store
        name = prepared['name']
        destination = root / 'plugins' / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if operation_id:
            self.control.operations.progress(operation_id, 75, '安装依赖并写入插件程序')
        async with plugin_dependencies.change(root, name, stage / 'program'):
            sources = load_sources(store)
            if plugin_conflict(root, name, sources=sources) or self.runtime.registry.loaded(name):
                raise ValueError('同名插件已存在')
            now = time.time()
            record.update(installed_at=now, updated_at=now,
                          program_hash=prepared['program_hash'], page=prepared['page'])
            os.rename(stage / 'program', destination)
            try:
                save_sources(store, {**sources, name: record})
                if enable or name in self.runtime.config.settings.plugins:
                    await self._toggle(name, enable)
            except BaseException:
                try:
                    save_sources(store, sources)
                finally:
                    shutil.rmtree(destination, ignore_errors=True)
                    self.runtime.registry.errors.pop(name, None)
                raise
        self.runtime.registry.errors.pop(name, None)
        self.runtime.registry.revision = uuid.uuid4().hex
        store.log('info', name, 'plugin.created' if record.get('development') else 'plugin.marketplace.installed')
        return {'name': name, 'enabled': enable, 'installed': True,
                'source': plugin_build.describe(record)}

    async def import_archive(self, path, include_data=False):
        async with self.control.lock:
            from ..plugin_packages import MAX_ARCHIVE
            if not Path(path).is_file() or Path(path).stat().st_size > MAX_ARCHIVE:
                raise ValueError('插件包不存在或超过 50 MiB')
            content = Path(path).read_bytes()
            return await install_archive(self.runtime.config, self.runtime.store, content, include_data)

    async def export_archive(self, identifier, include_data=False):
        async with self.control.lock:
            path = export_package(self.runtime.config, self.runtime.store, identifier, include_data)
            return path
