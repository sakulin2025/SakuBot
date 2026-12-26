"""Load plugin fixtures from sibling checkouts or a built image."""
import importlib
import importlib.util
from pathlib import Path
import sys
from unittest import SkipTest


def repository(name):
    for root in (Path(__file__).resolve().parents[2] / 'sakubot-plugins' / ('sbp-' + name),
                 Path('/app/preinstalled') / name):
        if (root / '__init__.py').is_file():
            return root
    raise SkipTest('Missing plugin checkout: sbp-' + name)


def plugin(name, child=''):
    key = 'fixture_sbp_' + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, repository(name) / '__init__.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return importlib.import_module(key + ('.' + child if child else ''))
