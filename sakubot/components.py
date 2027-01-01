"""System capability ownership and compatibility for consolidated components."""
import re
from pathlib import Path

SYSTEM_ROOT = Path(__file__).parent / 'system'
BUILTIN_ROOT = Path(__file__).parent / 'plugins'
ALIASES = {'pdf': 'office', 'documents': 'office', 'spreadsheets': 'office'}
RETIRED = frozenset({'affect', 'team', 'subagents', 'virtual_life'})


SHORT_ID = r'[a-z][a-z0-9_]{0,40}'
PUBLISHER_ID = r'[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?'
PACKAGE_ID = SHORT_ID + '@' + PUBLISHER_ID
PLUGIN_ID = SHORT_ID + '(?:@' + PUBLISHER_ID + ')?'


def short_id(identifier):
    return identifier.partition('@')[0]


def plugin_conflict(root, name, *, exclude=None, sources=()):
    """One local installation per short ID, including older publisher-qualified paths."""
    short = short_id(name)
    if builtin(short) or short in ALIASES or short in RETIRED:
        return True
    if any(key != exclude and short_id(key) == short for key in sources):
        return True
    directory = root / 'plugins'
    if not directory.is_dir():
        return False
    for path in directory.iterdir():
        key = path.name.removesuffix('.py')
        if key != exclude and short_id(key) == short and re.fullmatch(PLUGIN_ID, key):
            return True
    return False


def system_ids():
    return [p.name for p in sorted(SYSTEM_ROOT.iterdir()) if p.is_dir() and (p / '__init__.py').is_file()]


def canonical(identifier):
    return ALIASES.get(identifier, identifier)


def required(identifier):
    return bool(re.fullmatch(r'[a-z][a-z0-9_]{0,40}', identifier)) and (SYSTEM_ROOT / identifier / '__init__.py').is_file()


def builtin(identifier):
    return required(identifier) or (BUILTIN_ROOT / identifier / '__init__.py').is_file()


def optional_ids(identifiers):
    names = map(canonical, identifiers)
    return list(dict.fromkeys(name for name in names if name not in RETIRED and not required(name)))


def visible_ids(identifiers):
    return None if identifiers is None else optional_ids(identifiers)


def migrate_saved(store):
    personas = store.kv_get('personas', {})
    changed = False
    for row in personas.values():
        previous = row.get('visible_plugins')
        current = visible_ids(previous)
        if previous != current:
            row['visible_plugins'] = current
            changed = True
    if changed:
        store.kv_set('personas', personas)
