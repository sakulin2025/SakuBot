"""Readable ASCII function names; hashes are reserved for actual ambiguity."""
import hashlib
import re
import unicodedata
from collections import Counter


def slug(value):
    value = unicodedata.normalize('NFKD', value)
    return re.sub(r'[^a-z0-9]+', '_', value.lower()).strip('_')


def short(value, limit, identity):
    if len(value) <= limit:
        return value
    suffix = hashlib.sha256(identity.encode()).hexdigest()[:8]
    return value[:limit - 9].rstrip('_') + '_' + suffix


def namespace(source):
    parts = [part for part in slug(source.row['name']).split('_') if part and part != 'mcp']
    return short('_'.join(parts) or 'server', 20, source.id)


def tool_names(sources, source, catalog):
    prefix = namespace(source)
    if sum(namespace(other) == prefix for other in sources) > 1:
        suffix = hashlib.sha256(source.id.encode()).hexdigest()[:6]
        prefix = prefix[:13].rstrip('_') + '_' + suffix
    stems = {}
    for item in catalog:
        stem = slug(item.name) or 'tool'
        if stem.startswith(prefix + '_'):
            stem = stem[len(prefix) + 1:]
        elif '_' in prefix and stem.startswith(prefix.split('_')[0] + '_'):
            stem = stem[len(prefix.split('_')[0]) + 1:]
        stems[item.name] = stem
    duplicates = Counter(stems.values())
    result = {}
    budget = 64 - len('mcp__' + prefix + '__')
    for original, stem in stems.items():
        identity = source.id + '\0' + original
        if duplicates[stem] > 1:
            suffix = hashlib.sha256(identity.encode()).hexdigest()[:8]
            stem = stem[:budget - 9].rstrip('_') + '_' + suffix
        result[original] = 'mcp__' + prefix + '__' + short(stem, budget, identity)
    return result
