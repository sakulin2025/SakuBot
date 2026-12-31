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
    expected = {preinstalled.package_id(name) for name in preinstalled.IDS}
    bundles = preinstalled.repository_manifest()
    preinstalled.bootstrap(config, store)
    sources = plugin_build.load_sources(store)
    if set(bundles) != expected or set(sources) != expected or expected.intersection(config.settings.plugins):
        raise RuntimeError('Unexpected preinstalled plugins or enablement')
    asyncio.run(plugin_dependencies.restore(config.root, store, expected))
    if not (config.root / 'plugin_dependencies/.managed/signature').is_file():
        raise RuntimeError('Offline dependency restore failed')
    for name in sorted(expected):
        package = config.root / 'plugins' / name
        record, bundle = sources[name], bundles[name]
        if (record['sha256'] != bundle['sha256'] or record['marketplace']['package_id'] != name
                or record['marketplace']['revision'] != bundle['revision']
                or not preinstalled.matches_bundle(package, preinstalled.PACKAGES / name)):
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
