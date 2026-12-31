"""Explicit local development snapshots and market distribution changes."""
import asyncio
import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from .. import plugin_build as build, plugin_dependencies, plugin_migration, preinstalled
from ..marketplace_package import stage_release, release_key
from ..plugin_packages import identifier, program_path, tree_version, IGNORED


def source_path(root, value):
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('请使用源码目录的绝对路径，不能包含 ..')
    for base in (Path('/share'), root / 'workspace'):
        if not path.is_relative_to(base) or base.is_symlink():
            continue
        if root == Path('/data') and not (os.path.ismount(base) or
                base == root / 'workspace' and os.path.ismount(root)):
            # A nested bind mount can persist independently of /share.
            if not any(os.path.ismount(p) for p in (path, *path.parents) if p.is_relative_to(base)):
                continue
        try:
            real = path.resolve(strict=True)
        except (RuntimeError, OSError):
            raise ValueError('源码目录不存在或不可访问') from None
        if real != path or real == base or not real.is_relative_to(base.resolve()) or not real.is_dir():
            break
        for name in ('__init__.py', 'plugin.json'):
            if (real / name).is_symlink() or not (real / name).is_file():
                raise ValueError('源码根目录必须包含 plugin.json 和 __init__.py')
        build.scan_tree(real)
        return real
    raise ValueError('源码目录须位于持久挂载的 /share 或 /data/workspace 内')


def snapshot(root, value, dest):
    path = source_path(root, value)
    shutil.copytree(path, dest, symlinks=True, ignore=shutil.ignore_patterns(*IGNORED))
    build.scan_tree(dest)
    return tree_version(dest)


async def status(runtime, name):
    root = runtime.config.root
    program_path(root, name)
    record = build.load_sources(runtime.store).get(name, {})
    result = build.describe(record)
    if record.get('path'):
        def check():
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                return snapshot(root, record['path'], Path(tmp) / 'src')
        try:
            result['changed'] = await asyncio.to_thread(check) != record.get('fingerprint')
        except (OSError, ValueError, RuntimeError):
            result['unavailable'] = True
    return result


async def candidates(runtime, name):
    program_path(runtime.config.root, name)
    if build.load_sources(runtime.store).get(name, {}).get('marketplace'):
        return []
    catalog = await runtime.marketplace.snapshot()
    enabled = {s['id'] for s in catalog['sources'] if s['enabled'] and s['status'] == 'ok'}
    items = catalog['items']
    return [{k: item[k] for k in ('source_id','source_name','package_id','version','revision')}
            for item in items if item['source_id'] in enabled and item['id'] == name.partition('@')[0] and item['compatible']
            and not item['installed'] and not item['conflict']
            and not preinstalled.occupied(runtime.config, item['package_id'])]


def move(path, dest, rollback):
    if dest.exists() or dest.is_symlink():
        raise ValueError('插件目录冲突：' + dest.name)
    path.rename(dest)
    rollback.callback(dest.rename, path)


EXIT_KEY = 'control:pending-market-exit'


def begin_exit(root, store, name, stage, program, clear_data):
    # Persist the undo information before removing the instance for the network fetch.
    data = root / 'plugin_data' / name
    if clear_data and data.is_symlink():
        raise ValueError('插件数据目录不能是符号链接')
    saved = {}
    if clear_data:
        for prefix in (name + ':', 'agent:history:' + name + ':', 'agent:pending:' + name + ':'):
            saved.update(store.db.execute('SELECT key,value FROM kv WHERE substr(key,1,?)=?', (len(prefix), prefix)))
    store.kv_set(EXIT_KEY, dict(name=name, stage=stage.name, program=program.name, saved=saved,
                                record=build.load_sources(store)[name], clear_data=clear_data))


def recover_exit(root, store):
    pending = store.kv_get(EXIT_KEY)
    if not pending:
        return
    name = identifier(pending['name'])
    stage = root / 'temp' / pending['stage']
    if (stage.parent != root / 'temp' or not stage.name.startswith('development-')
            or stage.is_symlink() or pending['program'] not in (name,name+'.py')):
        raise ValueError('市场退出恢复路径无效')
    program = root / 'plugins' / pending['program']
    if (stage / 'old').exists():
        dest = root / 'plugins' / name
        if dest.exists():
            dest.rename(stage / 'interrupted')
        (stage / 'old').rename(program)
    if (stage / 'old.json').exists():
        (stage / 'old.json').rename(program.with_suffix('.json'))
    if (stage / 'data').exists():
        data = root / 'plugin_data' / name
        if data.exists():
            data.rename(stage / 'interrupted-data')
        (stage / 'data').rename(data)
    sources = build.load_sources(store)
    sources[name] = pending['record']
    build.save_sources(store, sources)
    with store.db:
        store.db.executemany('INSERT OR REPLACE INTO kv VALUES (?,?)', pending['saved'].items())
        store.db.execute('DELETE FROM kv WHERE key=?', (EXIT_KEY,))
    if stage.exists():
        shutil.rmtree(stage)


def clear(runtime, name, stage, rollback):
    data = runtime.config.root / 'plugin_data' / name
    if data.exists():
        move(data, stage / 'data', rollback)
    rollback.callback(shutil.rmtree, data, ignore_errors=True)
    db = runtime.store.db
    saved = runtime.store.kv_get(EXIT_KEY)['saved']
    rollback.callback(db.executemany, 'INSERT OR REPLACE INTO kv VALUES (?,?)', list(saved.items()))
    for prefix in (name + ':', 'agent:history:' + name + ':', 'agent:pending:' + name + ':'):
        args = (len(prefix), prefix)
        sql = 'DELETE FROM kv WHERE substr(key,1,?)=?'
        rollback.callback(db.execute, sql, args)
        runtime.store.execute(sql, args)


async def change(plugins, action, payload, operation):
    runtime = plugins.runtime
    root, store = runtime.config.root, runtime.store
    name = payload['id']
    async with plugins.control.lock:
        program = program_path(root, name)
        sources = build.load_sources(store)
        record = dict(sources.get(name, {}))
        market = record.get('marketplace')
        dev = bool(record.get('development'))
        converting = action == 'convert_marketplace'
        if action == 'dev_enable':
            record['development'] = True
        elif converting:
            if market or payload['package_id'].partition('@')[0] != name.partition('@')[0]:
                raise ValueError('只能转换同短 ID 的非市场插件')
            if dev == ('enter_development' in payload):
                raise ValueError('请按当前开发状态选择转换方式')
            target = payload['package_id']
            if (preinstalled.occupied(runtime.config, target) or target in sources
                    or (root / 'plugin_data' / target).exists()
                    or store.one('SELECT 1 FROM kv WHERE substr(key,1,?)=?', (len(target)+1, target+':'))):
                raise ValueError('目标插件已安装')
            market = {**payload, 'plugin_id': name.partition('@')[0]}
        elif action == 'marketplace_update':
            if dev or not market:
                raise ValueError('仅普通市场插件可更新')
        elif not dev:
            raise ValueError('请先开启开发状态')
        elif action == 'dev_bind':
            path = await asyncio.to_thread(source_path, root, payload['path'])
            manifest = json.loads((path / 'plugin.json').read_text(encoding='utf-8-sig'))
            if not isinstance(manifest, dict) or manifest.get('name') != name.partition('@')[0]:
                raise ValueError('源码清单与插件 ID 不一致')
            record['path'] = str(path)
        elif action == 'dev_unbind':
            record.pop('path', None)
        elif action == 'dev_exit':
            if payload.get('confirm') is not True or type(payload.get('clear_data')) is not bool:
                raise ValueError('须确认退出并明确是否清除数据')
            if not market and payload['clear_data']:
                raise ValueError('本地插件退出开发状态时保留数据')
            if market:
                record.pop('fingerprint', None)
                record.pop('applied_at', None)
            record.pop('development', None)
            record.pop('path', None)
        if action in ('dev_bind','dev_enable','dev_unbind') or action == 'dev_exit' and not market:
            sources[name] = record
            build.save_sources(store, sources)
            runtime.registry.revision = uuid.uuid4().hex
            return {'name': name, 'source': build.describe(record)}

        target = payload['package_id'] if converting else name
        def progress(percent, msg):
            plugins.control.operations.progress(operation, percent, msg)
            plugins.control.operations.log(operation, msg + '\n')

        progress(10, '校验源码或市场发行信息')
        release = None
        if action != 'dev_apply':
            release = await runtime.marketplace.resolve_plugin_update(market)
            binding = release['marketplace']
            if binding['package_id'] != target:
                raise ValueError('市场身份不匹配')
            if not converting and market.get('version'):
                old, new = release_key(market), release_key(binding)
                if old == new and record.get('sha256') and record['sha256'] != release['sha256']:
                    raise ValueError('同版本同修订安装包摘要已变化')
                if action == 'marketplace_update' and new <= old:
                    raise ValueError('没有可用更新')
            record.update(marketplace=binding, sha256=release['sha256'])
        if converting and payload.get('enter_development'):
            record['development'] = True
        preserve = converting and dev
        previous_deps = (program / 'requirements.txt').read_bytes() if (program / 'requirements.txt').is_file() else b''
        registry = runtime.registry
        loaded = registry.loaded(name)
        stopped = False
        directory = root / 'temp'
        directory.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory, prefix='development-') as tmp, ExitStack() as rollback:
            stage = Path(tmp)
            dest = root / 'plugins' / target
            rollback.callback(store.db.commit)

            def remove_program(path):
                move(path, stage / 'old', rollback)
                if path.suffix == '.py' and path.with_suffix('.json').exists():
                    move(path.with_suffix('.json'), stage / 'old.json', rollback)

            async def stop():
                nonlocal stopped
                if not stopped:
                    await plugins.idle(name)
                    stopped = True
                    await registry.disable(name)

            try:
                progress(25, '准备插件程序')
                if action == 'dev_exit':
                    await stop()
                    begin_exit(root, store, name, stage, program, payload['clear_data'])
                    rollback.callback(store.execute, 'DELETE FROM kv WHERE key=?', (EXIT_KEY,))
                    remove_program(program)
                    if payload['clear_data']:
                        clear(runtime, name, stage, rollback)
                if release:
                    await stage_release(stage, release, binding['plugin_id'])
                    source = stage / 'repo'
                else:
                    source = await asyncio.to_thread(source_path, root, record.get('path', ''))
                progress(45, '校验插件并构建页面')
                prepared = await build.prepare_program(source, stage / 'program', expected_name=target, development=not release,
                    log=lambda msg: plugins.control.operations.log(operation, msg))
                requirements = stage / 'program/requirements.txt'
                changed = not preserve and previous_deps != (requirements.read_bytes() if requirements.is_file() else b'')
                progress(65, '解析依赖')
                if preserve:
                    async with plugin_dependencies.change(root, name, stage / 'program', validate_only=True):
                        pass
                replacement = program if preserve else stage / 'program'
                async with plugin_dependencies.change(root, name, replacement, before_swap=stop):
                    progress(80, '迁移身份和数据' if converting else '替换插件程序')
                    if not preserve:
                        record.update(program_hash=prepared['program_hash'], page=prepared['page'], updated_at=time.time())
                    if action == 'dev_apply':
                        record.update(fingerprint=prepared['fingerprint'], applied_at=time.time())
                    sources[name] = record
                    if converting:
                        plugin_migration.convert(runtime, sources, name, rollback)
                        program = program_path(root, target)
                    else:
                        rollback.callback(build.save_sources, store, build.load_sources(store))
                        build.save_sources(store, sources)
                    if not preserve:
                        if action != 'dev_exit':
                            remove_program(program)
                        move(stage / 'program', dest, rollback)
                    progress(95, '恢复启用状态')
                    if loaded:
                        await registry.enable(target, start=runtime.sources_started)
                    if action == 'dev_exit':
                        store.execute('DELETE FROM kv WHERE key=?', (EXIT_KEY,))
            except BaseException:
                if stopped:
                    try:
                        await registry.disable(target)
                    finally:
                        rollback.close()
                        if loaded:
                            await registry.enable(name, start=runtime.sources_started)
                raise
            rollback.pop_all()
        registry.errors.pop(name, None)
        registry.revision = uuid.uuid4().hex
        return {'name': target, 'enabled': loaded, 'source': build.describe(record),
                'dependencies_changed': changed, 'restart_recommended': changed}
