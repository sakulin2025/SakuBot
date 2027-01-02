"""Verify first-run installation in a disposable, network-disabled release container."""
import asyncio
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from sakubot import __version__, plugin_dependencies, plugin_build, preinstalled
from sakubot.config import Config
from sakubot.plugin_packages import check_requirements
from sakubot.store import Store


def verify(version):
    if version != __version__:
        raise RuntimeError(f'Expected {version}, got {__version__}')
    config = Config()
    store = Store(config.root)
    expected = set(preinstalled.IDS)
    package_ids = {preinstalled.package_id(name) for name in expected}
    bundles = preinstalled.repository_manifest()
    preinstalled.bootstrap(config, store)
    sources = plugin_build.load_sources(store)
    for label, actual, wanted in [('bundle packages', set(bundles), package_ids),
                                  ('runtime sources', set(sources), expected)]:
        if actual != wanted:
            raise RuntimeError(f'Unexpected {label}: missing={sorted(wanted - actual)}, extra={sorted(actual - wanted)}')
    enabled = (expected | package_ids).intersection(config.settings.plugins)
    if enabled:
        raise RuntimeError(f'Preinstalled plugins enabled by default: {sorted(enabled)}')
    asyncio.run(plugin_dependencies.restore(config.root, store, expected))
    if not (config.root / 'plugin_dependencies/.managed/signature').is_file():
        raise RuntimeError('Offline dependency restore failed')
    for name in sorted(expected):
        package = config.root / 'plugins' / name
        package_id = preinstalled.package_id(name)
        record, bundle = sources[name], bundles[package_id]
        if (record['sha256'] != bundle['sha256'] or record['marketplace']['package_id'] != package_id
                or record['marketplace']['revision'] != bundle['revision']
                or not preinstalled.matches_bundle(package, preinstalled.PACKAGES / package_id)):
            raise RuntimeError(f'Incorrect installation: {name}')
        if bundle['web']['build'] != 'none' and not (package / 'web/dist/index.html').is_file():
            raise RuntimeError(f'Missing compiled page: {name}')
        if not all(dep['satisfied'] for dep in check_requirements(package)):
            raise RuntimeError(f'Unsatisfied dependencies: {name}')
        print(name, bundle['version'], bundle['revision'], record['page']['mode'])
    print(f'SakuBot {version}: verified {len(expected)} offline installations')


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        os.environ['SAKUBOT_DATA'] = root
        verify(sys.argv[1])
