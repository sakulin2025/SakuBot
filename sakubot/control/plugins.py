"""Plugin lifecycle transactions without HTTP or Agent-specific dependencies."""
import asyncio
import copy
import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from . import git_sources
from ..marketplace_package import stage_release
from .. import plugin_git, preinstalled, plugin_dependencies
from ..components import builtin, canonical, required
from ..plugin_git import (clone_ref, load_sources, page_rebuild_required, prepare_program,
                          public_url, remote_commit, resolve_remote_ref, save_sources,
                          validate_ref, validate_subdir, validate_url)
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

    def _git_log(self, operation_id):
        if not operation_id:
            return None
        return lambda message: self.control.operations.log(operation_id, message)

    @staticmethod
    def _requirements_text(path):
        file = path / 'requirements.txt'
        if not file.is_file() or file.is_symlink():
            return ''
        try:
            lines = file.read_text(encoding='utf-8-sig').splitlines()
        except (OSError, UnicodeError):
            return ''
        return '\n'.join(line.strip() for line in lines if line.strip() and not line.strip().startswith('#'))

    async def install_git(self, url, ref='', subdir='', enable=False, operation_id='', *, marketplace=None):
        if type(enable) is not bool:
            raise ValueError('插件启用状态无效')
        async with self.control.lock:
            if marketplace is not None:
                release = await self.runtime.marketplace.resolve_plugin_update(marketplace)
                if marketplace.get('sha256', release['commit']) != release['commit']:
                    raise ValueError('安装包已变化，请刷新市场后重试')
                marketplace = release['marketplace']
                url, subdir = release['url'], ''
            else:
                url = validate_url(url)
                ref = validate_ref(ref)
                subdir = validate_subdir(subdir)
            root = self.runtime.config.root
            staging_root = root / 'temp'
            staging_root.mkdir(parents=True, exist_ok=True)
            if operation_id:
                self.control.operations.progress(operation_id, 15, '下载插件')
            log = self._git_log(operation_id)
            with tempfile.TemporaryDirectory(dir=staging_root, prefix='plugin-git-') as tmp:
                stage = Path(tmp)
                if marketplace is not None:
                    resolved = release
                    commit = await stage_release(stage, release, marketplace['plugin_id'])
                else:
                    resolved = await resolve_remote_ref(url, ref)
                    commit = await clone_ref(url, resolved, stage / 'repo', log=log)
                expected_name = marketplace['plugin_id'] if marketplace is not None else ''
                if operation_id:
                    self.control.operations.progress(operation_id, 45, '校验并构建插件')
                prepared = await prepare_program(stage / 'repo', subdir, stage / 'program',
                                                 expected_name=expected_name, log=log)
                name = (marketplace['package_id'] if marketplace is not None
                        else plugin_git.git_identity(prepared['name'], url))
                destination = root / 'plugins' / name
                single = destination.with_suffix('.py')
                if destination.exists() or destination.is_symlink() or single.exists() or single.is_symlink():
                    raise ValueError('同名插件已存在')
                destination.parent.mkdir(parents=True, exist_ok=True)
                if operation_id:
                    self.control.operations.progress(operation_id, 75, '安装依赖并写入插件程序')
                async with plugin_dependencies.change(root, name, stage / 'program'):
                    os.rename(stage / 'program', destination)
                    now = time.time()
                    resolved_subdir = prepared['subdir']
                    record = {
                        'url': url, 'ref': resolved['ref'], 'ref_kind': resolved['ref_kind'],
                        'subdir': resolved_subdir, 'commit': commit,
                        'installed_at': now, 'updated_at': now,
                        'program_hash': prepared['program_hash'], 'page': prepared['page'],
                    }
                    if marketplace is not None:
                        record['marketplace'] = marketplace
                    store = self.runtime.store
                    sources = load_sources(store)
                    try:
                        sources[name] = record
                        save_sources(store, sources)
                        if enable:
                            await self._toggle(name, True)
                    except BaseException:
                        if enable:
                            try:
                                await self.runtime.registry.disable(name)
                            except Exception:
                                pass
                        sources.pop(name, None)
                        try:
                            save_sources(store, sources)
                        except Exception:
                            pass
                        if destination.is_dir() and not destination.is_symlink():
                            shutil.rmtree(destination, ignore_errors=True)
                        elif destination.exists() or destination.is_symlink():
                            destination.unlink(missing_ok=True)
                        raise
                self.runtime.registry.errors.pop(name, None)
                self.runtime.registry.revision = uuid.uuid4().hex
                store.log('info', name, 'plugin.git.installed', data={
                    'url': public_url(url), 'ref': resolved['ref'], 'ref_kind': resolved['ref_kind'],
                    'subdir': resolved_subdir, 'commit': commit, 'enabled': enable,
                    **({'marketplace_source': marketplace['source_id']} if marketplace is not None else {}),
                })
                return {
                    'name': name, 'commit': commit, 'ref': resolved['ref'],
                    'ref_kind': resolved['ref_kind'], 'subdir': resolved_subdir,
                    'enabled': enable, 'installed': True,
                    'source': git_sources.describe(name, record, runtime=self.runtime),
                }

    async def unbind_marketplace(self, identifier, *, confirm=False):
        if confirm is not True:
            raise ValueError('请确认解除市场绑定')
        async with self.control.lock:
            store = self.runtime.store
            records = load_sources(store)
            record = records.get(identifier)
            if not isinstance(record, dict):
                raise ValueError('该插件不是通过 Git 安装的')
            binding = git_sources.marketplace_binding(record)
            if not binding:
                raise ValueError('该插件未绑定插件市场')
            if binding.get('package_id'):
                raise ValueError('市场安装包没有默认 Git 分支，请添加并切换开发源')
            updated = copy.deepcopy(record)
            updated.pop('marketplace', None)
            branch_resolved = False
            try:
                resolved = await resolve_remote_ref(updated['url'], '')
                updated['ref'] = resolved['ref']
                updated['ref_kind'] = resolved['ref_kind']
                branch_resolved = True
            except (ValueError, RuntimeError):
                pass
            records[identifier] = updated
            save_sources(store, records)
            self.runtime.registry.revision = uuid.uuid4().hex
            store.log('warning', identifier, 'plugin.git.marketplace_unbound', data={
                'source_id': binding['source_id'],
                'source_name': binding['source_name'],
                'url': public_url(updated.get('url', '')),
                'ref': updated.get('ref', ''),
                'ref_kind': updated.get('ref_kind', ''),
                'branch_resolved': branch_resolved,
            })
            return {
                'name': identifier,
                'unbound': True,
                'branch_resolved': branch_resolved,
                'previous_source_id': binding['source_id'],
                'source': git_sources.describe(identifier, updated, runtime=self.runtime),
            }

    async def set_dev(self, identifier, target=None):
        async with self.control.lock:
            store = self.runtime.store
            records = load_sources(store)
            record = records.get(identifier)
            if not record or not git_sources.sources(identifier, record)[1]:
                raise ValueError('仅预装 Git 插件支持开发源')
            if git_sources.sources(identifier, record)[0] == 'dev':
                raise ValueError('使用中的开发源请通过切换并更新修改，移除前请先切回官方')
            if target is None:
                record.pop('dev', None)
            else:
                _, dest, _, _ = await git_sources.preview(self.runtime, identifier, record,
                                                          {**target, 'mode': 'dev'})
                record['dev'] = dest
            record['active'] = 'marketplace' if record.get('marketplace') else 'official'
            save_sources(store, records)
            self.runtime.registry.revision = uuid.uuid4().hex
            return {'name': identifier, 'source': git_sources.describe(identifier, record, runtime=self.runtime)}

    async def check_git(self, identifier, target=None):
        record = load_sources(self.runtime.store).get(identifier)
        if not isinstance(record, dict):
            raise ValueError('该插件不是通过 Git 安装的')
        _, _, _, check = await git_sources.preview(self.runtime, identifier, record, target or {})
        current_sdk = plugin_git.sdk_version()
        page = record.get('page') or {}
        changed = page_rebuild_required(record, current_sdk)
        source = git_sources.describe(identifier, record, runtime=self.runtime)
        return {**check, 'name': identifier, 'source': source, **git_sources.location(source),
                'commit': record.get('commit', ''), 'sdk_changed': changed,
                'page_rebuild_required': changed, 'page_mode': page.get('mode', 'none'),
                'sdk_version': page.get('sdk_version', ''), 'current_sdk_version': current_sdk,
                'checked_at': time.time()}

    async def update_git(self, identifier, *, force=False, operation_id='', target=None,
                         check_token='', confirm=False):
        async with self.control.lock:
            store = self.runtime.store
            root = self.runtime.config.root
            sources = load_sources(store)
            record = sources.get(identifier)
            if not isinstance(record, dict):
                raise ValueError('该插件不是通过 Git 安装的')
            old_program = program_path(root, identifier)
            if not old_program.is_dir() or old_program.is_symlink():
                raise ValueError('Git 安装的插件程序目录无效')
            mode, dest, current_hash, checked = await git_sources.preview(
                self.runtime, identifier, record, target or {})
            if (target or check_token) and check_token != checked['check_token']:
                raise ValueError('检查结果已变化，请重新检查')
            if checked['warnings'] and (confirm is not True or not check_token):
                raise ValueError('请检查并确认风险：' + '，'.join(checked['warnings']))
            url, ref, kind, subdir = (dest[key] for key in ('url', 'ref', 'ref_kind', 'subdir'))
            ref_info = {**dest, 'commit': checked['remote_commit']}
            sdk_changed = page_rebuild_required(record, plugin_git.sdk_version())
            was_loaded = self.runtime.registry.loaded(identifier)
            if not target and checked['relation'] == 'same' and not sdk_changed and not checked['local_modified']:
                return {
                    'name': identifier, 'updated': False, 'commit': record.get('commit', ''),
                    'enabled': was_loaded, 'message': '已是最新版本',
                    'source': git_sources.describe(identifier, record, runtime=self.runtime),
                }
            staging_root = root / 'temp'
            staging_root.mkdir(parents=True, exist_ok=True)
            if operation_id:
                self.control.operations.progress(operation_id, 15, '下载插件')
            log = self._git_log(operation_id)
            old_requirements = self._requirements_text(old_program)
            with tempfile.TemporaryDirectory(dir=staging_root, prefix='plugin-git-update-') as tmp:
                stage = Path(tmp)
                if mode == 'marketplace':
                    commit = await stage_release(stage, {**ref_info, 'marketplace': checked['marketplace']}, identifier)
                else:
                    commit = await clone_ref(url, ref_info, stage / 'repo', log=log)
                if commit != checked['remote_commit']:
                    raise ValueError('目标提交已变化，请重新检查')
                if operation_id:
                    self.control.operations.progress(operation_id, 45, '校验并构建插件')
                prepared = await prepare_program(
                    stage / 'repo', subdir, stage / 'program', expected_name=identifier, log=log)
                new_hash = prepared['program_hash']
                new_requirements = self._requirements_text(stage / 'program')
                dependencies_changed = old_requirements != new_requirements
                await self.idle(identifier, force)
                previous_record = copy.deepcopy(record)
                plugins_root = root / 'plugins'
                plugins_root.mkdir(parents=True, exist_ok=True)
                publish_stage = plugins_root / ('.publish-' + uuid.uuid4().hex)
                os.rename(stage / 'program', publish_stage)
                old_backup = plugins_root / ('.previous-' + uuid.uuid4().hex)
                now = time.time()
                new_record = {
                    **record, 'url': url, 'ref': ref, 'ref_kind': kind,
                    'subdir': prepared['subdir'], 'commit': commit, 'updated_at': now,
                    'installed_at': record.get('installed_at', now),
                    'program_hash': new_hash, 'page': prepared['page'],
                }
                if mode == 'marketplace' and checked.get('marketplace'):
                    new_record['marketplace'] = checked['marketplace']
                    new_record['active'] = 'marketplace'
                elif mode in ('official', 'dev'):
                    new_record['active'] = mode
                    new_record['dev'] = (git_sources.location(new_record) if mode == 'dev'
                                         else git_sources.sources(identifier, record)[2])
                backup_moved = swapped = disabled = False

                async def stop():
                    nonlocal disabled
                    if mode == 'marketplace':
                        current_mkt = await self.runtime.marketplace.resolve_plugin_update(
                            record['marketplace'], refresh=True)
                        if (current_mkt['commit'] != commit or current_mkt['ref'] != ref
                                or current_mkt['marketplace'] != checked['marketplace']):
                            raise ValueError('目标提交已变化，请重新检查')
                    elif await remote_commit(dest) != commit:
                        raise ValueError('目标提交已变化，请重新检查')
                    await self.idle(identifier, force)
                    disabled = True
                    await self.runtime.registry.disable(identifier)

                try:
                    if operation_id:
                        self.control.operations.progress(operation_id, 75, '更新依赖并替换插件程序')
                    async with plugin_dependencies.change(root, identifier, publish_stage, before_swap=stop):
                        if (git_sources.fingerprint(root, identifier) != current_hash
                                or load_sources(store).get(identifier) != record):
                            raise ValueError('来源、目标提交或本地程序已变化，请重新检查')
                        os.rename(old_program, old_backup)
                        backup_moved = True
                        try:
                            os.rename(publish_stage, old_program)
                            swapped = True
                        except BaseException:
                            os.rename(old_backup, old_program)
                            backup_moved = False
                            raise
                        current_sources = load_sources(store)
                        current_sources[identifier] = new_record
                        save_sources(store, current_sources)
                        if was_loaded:
                            await self._toggle(identifier, True, force=force)
                except BaseException as exc:
                    if not disabled:
                        shutil.rmtree(publish_stage, ignore_errors=True)
                        raise
                    try:
                        await self.runtime.registry.disable(identifier)
                    except Exception:
                        pass
                    try:
                        if swapped and (old_program.exists() or old_program.is_symlink()):
                            if old_program.is_dir() and not old_program.is_symlink():
                                shutil.rmtree(old_program)
                            else:
                                old_program.unlink(missing_ok=True)
                        if backup_moved and (old_backup.exists() or old_backup.is_symlink()):
                            os.rename(old_backup, old_program)
                    except Exception as rollback_error:
                        store.log('error', identifier, 'plugin.git.rollback_failed', data={
                            'error': type(rollback_error).__name__})
                    if publish_stage.exists() or publish_stage.is_symlink():
                        if publish_stage.is_dir() and not publish_stage.is_symlink():
                            shutil.rmtree(publish_stage, ignore_errors=True)
                        else:
                            publish_stage.unlink(missing_ok=True)
                    try:
                        current_sources = load_sources(store)
                        current_sources[identifier] = previous_record
                        save_sources(store, current_sources)
                    except Exception:
                        pass
                    if was_loaded:
                        try:
                            await self.runtime.registry.enable(identifier, start=self.runtime.sources_started)
                        except Exception as rollback_error:
                            store.log('error', identifier, 'plugin.git.rollback_failed', data={
                                'error': type(rollback_error).__name__})
                    raise
                else:
                    if old_backup.is_dir() and not old_backup.is_symlink():
                        shutil.rmtree(old_backup, ignore_errors=True)
                    elif old_backup.exists() or old_backup.is_symlink():
                        old_backup.unlink(missing_ok=True)
                    self.runtime.registry.errors.pop(identifier, None)
                    self.runtime.registry.revision = uuid.uuid4().hex
                    store.log('info', identifier, 'plugin.git.updated', data={
                        'url': public_url(url), 'ref': ref, 'ref_kind': kind,
                        'subdir': prepared['subdir'], 'commit': commit,
                        'previous_commit': record.get('commit', ''), 'enabled': was_loaded,
                    })
                    return {
                        'name': identifier, 'updated': True, 'commit': commit,
                        'previous_commit': record.get('commit', ''), 'enabled': was_loaded,
                        'ref': ref, 'ref_kind': kind, 'subdir': prepared['subdir'],
                        'dependencies_changed': dependencies_changed,
                        'restart_recommended': dependencies_changed,
                        'page': {'mode': prepared['page'].get('mode', 'none'),
                                 'sdk_version': prepared['page'].get('sdk_version', '')},
                        'source': git_sources.describe(identifier, new_record, runtime=self.runtime),
                    }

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
