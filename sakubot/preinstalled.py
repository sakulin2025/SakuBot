"""Install bundled third-party plugins once on first deployment or conversion from built-in."""
import io
import json
import time
import zipfile
from pathlib import Path

from . import plugin_build
from .components import plugin_conflict
from .plugin_packages import add_tree, import_package, program_path, tree_version

FORMER_BUILTINS = ('qq', 'mattermost')
IDS = FORMER_BUILTINS + ('ssh_devices', 'qweather', 'deepseek_balance', 'alist_manage', 'ha_control', 'mimo_audio')
PACKAGES = Path(__file__).resolve().parent.parent / 'preinstalled'
KEY = 'preinstalled:state'


def package_id(name):
    return name.partition('@')[0] + '@sakulin2025'


def bundle_ids():
    return IDS


def bundle_key(name, manifest):
    return name if name in manifest else package_id(name)


def repository_manifest():
    try:
        data = json.loads((PACKAGES / 'sources.json').read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def market_binding(name, version=''):
    return {'source_id': 'official', 'source_name': 'SakuBot 插件市场',
            'plugin_id': name.partition('@')[0], 'package_id': package_id(name), 'version': version}


def migrate_sources(config, store):
    sources = plugin_build.load_sources(store)
    ids = set((store.kv_get(KEY) or {}).get('ids', []))
    changed = False
    for name, record in sources.items():
        if not isinstance(record, dict):
            continue
        old = record.get('marketplace') or {}
        if isinstance(old, dict) and isinstance(old.get('package_id'), str) and '/' in old['package_id']:
            publisher, _, short = old['package_id'].partition('/')
            if short == name.partition('@')[0]:
                old['package_id'] = short + '@' + publisher
                changed = True
        if not isinstance(old, dict) or old.get('package_id'):
            continue
        url = str(record.get('url') or '').removesuffix('.git')
        bundled = name in IDS and name in ids
        original = (url == f'https://github.com/sakulin2025/sbp-{name}'
                    and record.get('ref') == 'main' and not record.get('subdir'))
        if not (bundled and (original or record.get('active') == 'dev') or old):
            continue
        try:
            manifest = json.loads((config.root / 'plugins' / name / 'plugin.json').read_text())
            version = manifest.get('version', '')
        except (OSError, ValueError, AttributeError):
            continue
        if old:
            # Only migrate identities that can be tied to their original publisher.
            if not url.startswith('https://github.com/sakulin2025/sbp-') or url.split('/')[-1] != 'sbp-' + name:
                continue
        if record.get('active') == 'dev':
            version = ''
        else:
            record['active'] = 'marketplace'
        record['marketplace'] = {**old, **market_binding(name, version),
                                 'source_id': old.get('source_id', 'official')}
        changed = True
    if changed:
        plugin_build.save_sources(store, sources)


def matches_bundle(program, directory):
    # The old importer reformatted plugin.json. Repository ignore rules and
    # SDK-generated assets do not identify the plugin source revision.
    def files(root):
        return {path for path in plugin_build.scan_tree(root)
                if path.parts[:2] != ('web', 'dist') and path.name != '.gitignore'}
    paths = files(directory)
    if not program.is_dir() or files(program) != paths:
        return False
    for path in paths:
        left, right = program / path, directory / path
        if path.name == 'plugin.json':
            if json.loads(left.read_text()) != json.loads(right.read_text()):
                return False
        elif left.read_bytes() != right.read_bytes():
            return False
    return True


def bind_repositories(config, store, names):
    bundles = repository_manifest()
    if not bundles:
        return False
    sources = plugin_build.load_sources(store)
    sdk = plugin_build.sdk_version()
    for name in names:
        key = bundle_key(name, bundles)
        bundle_record = bundles.get(key, {})
        market = bundle_record.get('package_id') == package_id(name)
        if name in sources or not market:
            continue
        try:
            program = program_path(config.root, name)
            if not program.is_dir():
                continue
            bundle = PACKAGES / key
            matched = matches_bundle(program, bundle)
            version = tree_version(program)
        except (ValueError, OSError):
            continue
        web = program / 'web'
        mode = 'source' if (web / 'index.html').is_file() else (
            'prebuilt' if (web / 'dist/index.html').is_file() else 'none')
        record = bundles[key]
        if market:
            release = record['version'] if matched else ''
            binding = market_binding(name, release)
            if matched:
                binding.update(revision=record['revision'], web=record['web'])
            record = {'marketplace': binding, 'sha256': record['sha256'] if matched else ''}
        now = time.time()
        sources[name] = {
            **record,
            'program_hash': version if matched else '', 'installed_at': now, 'updated_at': now,
            'page': {'mode': mode, 'sdk_version': sdk if mode == 'source' and matched else '',
                     'source_hash': plugin_build.hash_web(web, mode)},
        }
    plugin_build.save_sources(store, sources)
    return True


def bootstrap(config, store):
    migrate_sources(config, store)
    plugin_build.migrate_records(store)
    if not PACKAGES.is_dir():
        return
    state = store.kv_get(KEY)
    if state is None:
        state = {'status': 'installing' if config.fresh_install else 'complete', 'ids': []}
        store.kv_set(KEY, state)
    # Old installations may still list Mattermost after its program was removed.
    # Keep conversion independent of the removable catalog labels.
    fresh = state.get('status') == 'installing'
    convert = not state.get('messaging_converted')
    # Retired bundles remain installed as ordinary third-party plugins.
    bundles = repository_manifest()
    catalog = tuple(next((old for old in state.get('ids', []) if old.partition('@')[0] == short
                          and (config.root / 'plugins' / old).exists()), short) for short in bundle_ids())
    ids = state['ids'] = [name for name in state.get('ids', []) if name in catalog]
    # Older images recorded one flag for the whole initial catalog. Only
    # consider new IDs once, so unbinding an existing repository is durable.
    processed = set(state.get('repository_ids', ids if state.get('repositories_bound') else []))
    candidates = set(ids) - processed
    for name in catalog:
        install = fresh or (convert and name.partition('@')[0] in FORMER_BUILTINS)
        if not install and name in ids:
            continue
        try:
            program_path(config.root, name)
        except ValueError:
            if not install:
                continue
            if plugin_conflict(config.root, name):
                continue
            directory = PACKAGES / bundle_key(name, bundles)
            web = directory / 'web'
            has_page_source = (web / 'index.html').is_file()
            if not (directory / '__init__.py').is_file() or (has_page_source and not (web / 'dist' / 'index.html').is_file()):
                raise RuntimeError('预装插件包不完整：' + name)
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('sakubot-plugin.json', json.dumps({'format': 'sakubot-plugin', 'version': 1, 'id': name, 'state_included': False}))
                add_tree(archive, directory, 'plugin')
            import_package(config, store, data.getvalue())
            candidates.add(name)
        if name not in ids:
            ids.append(name)
            if name not in processed:
                candidates.add(name)
    if (set(catalog) - processed or candidates) and bind_repositories(config, store, sorted(candidates)):
        state['repository_ids'] = sorted(processed.union(catalog))
        state['repositories_bound'] = True
    state.update(status='complete', messaging_converted=True)
    if state != store.kv_get(KEY):
        store.kv_set(KEY, state)
