"""Lossless, content-addressed run traces. Only the small projection lives in runs."""
import hashlib
import json
import zlib
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS trace_objects (
    id INTEGER PRIMARY KEY, digest BLOB UNIQUE NOT NULL, content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS trace_manifests (
    id INTEGER PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, checksum BLOB NOT NULL, recipe BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS trace_links (
    manifest INTEGER NOT NULL, object_id INTEGER NOT NULL, PRIMARY KEY(manifest,object_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS trace_link_object ON trace_links(object_id);
CREATE TABLE IF NOT EXISTS trace_wakes (
    run_id TEXT NOT NULL, event_id INTEGER NOT NULL, position INTEGER NOT NULL,
    detail BLOB NOT NULL, PRIMARY KEY(run_id,event_id)
) WITHOUT ROWID;
"""
MARKER = '_sakubot_trace_v1'
PROJECT = ('agent_id', 'persona_id', 'agent_profile', 'wake_goal', 'manual_compression', 'context_maintenance')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def digest(data):
    return hashlib.sha256(data).digest()


@dataclass
class Packed:
    projection: str
    checksum: bytes
    recipe: list
    objects: dict
    wakes: list


def wake_rows(requests, put):
    """Only index the first captured request containing each wake, in wire order."""
    seen = set()
    for position, request in enumerate(requests):
        if not isinstance(request, dict):
            continue
        sources = request.get('message_sources')
        if not isinstance(sources, list):
            continue
        body = request.get('body')
        messages = body.get('messages') if isinstance(body, dict) else None
        tails = request.get('message_tails')
        for src in sources:
            if not isinstance(src, dict) or src.get('kind') != 'wake':
                continue
            event = src.get('event_id')
            if type(event) is not int or event in seen:
                continue
            seen.add(event)
            detail = {'step': request.get('step'), 'messages': [], 'injections': []}
            for i, source in enumerate(sources):
                if not isinstance(source, dict) or not isinstance(messages, list) or i >= len(messages):
                    continue
                kind, owner = source.get('kind'), source.get('event_id')
                if kind == 'temporary' and owner in (None, event):
                    group = 'injections'
                elif kind in ('wake', 'wake_context', 'source_change') and owner == event:
                    group = 'messages'
                else:
                    continue
                if not isinstance(messages[i], dict):
                    continue
                item = {'index': i, 'source': source, 'digest': put(messages[i]).hex()}
                if isinstance(tails, list) and i < len(tails) and tails[i]:
                    item['tail'] = tails[i]
                detail[group].append(item)
            yield event, position, zlib.compress(encode(detail).encode())


def pack(trace, original=None):
    """A recipe is a sequence of literal JSON fragments and integer object slots.

    No reserved values are inserted into user data. Joining the raw fragments
    preserves key order, repeated messages, numeric spelling and nested payloads.
    """
    objects, slots, parts = {}, {}, []
    checksum = hashlib.sha256()

    def put(value):
        raw = encode(value).encode()
        key = digest(raw)
        objects.setdefault(key, raw)
        return key

    def literal(text):
        parts.append(text)
        checksum.update(text.encode())

    def ref(value):
        key = put(value)
        parts.append(slots.setdefault(key, len(slots)))
        checksum.update(objects[key])

    def walk(value, kind):
        if isinstance(value, list) and kind in ('messages', 'api_requests', 'function_snapshots'):
            literal('[')
            for i, child in enumerate(value):
                if i:
                    literal(',')
                if kind == 'messages':
                    ref(child)
                else:
                    walk(child, 'request' if kind == 'api_requests' else 'snapshot')
            literal(']')
        elif isinstance(value, dict) and kind in ('root', 'request', 'snapshot', 'body'):
            literal('{')
            for i, (name, child) in enumerate(value.items()):
                if i:
                    literal(',')
                literal(encode(name) + ':')
                if ((kind == 'root' and name in ('messages', 'api_requests', 'function_snapshots'))
                        or (kind == 'request' and name == 'body') or (kind == 'body' and name == 'messages')):
                    walk(child, name)
                elif isinstance(child, (list, dict)) or (isinstance(child, str) and len(child) > 512):
                    ref(child)
                else:
                    literal(encode(child))
            literal('}')
        else:
            ref(value)

    walk(trace, 'root')
    data = trace if isinstance(trace, dict) else {}
    projection = {key: data[key] for key in PROJECT if key in data}
    requests = data.get('api_requests')
    projection[MARKER] = {'requests': len(requests) if isinstance(requests, list) else None}
    # Noncanonical historical JSON (spacing, duplicate keys, unusual floats)
    # gets an exact byte-preserving fallback instead of being normalized.
    if original is not None and checksum.digest() != digest(original):
        checksum = hashlib.sha256(original)
        objects = {checksum.digest(): original}
        slots, parts = {checksum.digest(): 0}, [0]
    wakes = list(wake_rows(requests, put)) if isinstance(requests, list) else []
    return Packed(encode(projection), checksum.digest(), parts, objects, wakes)


def pack_text(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        value = None
    return pack(value, raw)


def batches(values):
    for start in range(0, len(values), 500):
        chunk = values[start:start + 500]
        yield ','.join('?' for _ in chunk), chunk


def write(db, run_id, packed):
    """Caller owns the transaction. Replace only changed references."""
    ids = {}
    for params, chunk in batches(list(packed.objects)):
        ids.update(db.execute(f'SELECT digest,id FROM trace_objects WHERE digest IN ({params})', chunk))
    ordered = []
    for key, raw in packed.objects.items():
        if key not in ids:
            ids[key] = db.execute('INSERT INTO trace_objects(digest,content) VALUES (?,?)',
                                  (key, zlib.compress(raw, 6))).lastrowid
        ordered.append(ids[key])
    recipe = zlib.compress(encode([ordered, packed.recipe]).encode(), 3)
    db.execute("""INSERT INTO trace_manifests(run_id,checksum,recipe) VALUES (?,?,?)
                  ON CONFLICT(run_id) DO UPDATE SET checksum=excluded.checksum,recipe=excluded.recipe""",
               (run_id, packed.checksum, recipe))
    manifest = db.execute('SELECT id FROM trace_manifests WHERE run_id=?', (run_id,)).fetchone()[0]
    old = {row[0] for row in db.execute('SELECT object_id FROM trace_links WHERE manifest=?', (manifest,))}
    new = set(ordered)
    db.executemany('INSERT INTO trace_links VALUES (?,?)', ((manifest, key) for key in sorted(new - old)))
    for key in old - new:
        db.execute('DELETE FROM trace_links WHERE manifest=? AND object_id=?', (manifest, key))
        db.execute('DELETE FROM trace_objects WHERE id=? AND NOT EXISTS '
                   '(SELECT 1 FROM trace_links WHERE object_id=?)', (key, key))
    db.execute('DELETE FROM trace_wakes WHERE run_id=?', (run_id,))
    db.executemany('INSERT INTO trace_wakes VALUES (?,?,?,?)', ((run_id, *row) for row in packed.wakes))


def unpack(key, content):
    raw = zlib.decompress(content)
    if digest(raw) != key:
        raise RuntimeError('运行轨迹内容校验失败')
    return raw


def read_object(db, key):
    row = db.execute('SELECT content FROM trace_objects WHERE digest=?', (key,)).fetchone()
    if not row:
        raise RuntimeError('运行轨迹内容缺失')
    return unpack(key, row[0])


def restore(db, run_id):
    row = db.execute('SELECT checksum,recipe FROM trace_manifests WHERE run_id=?', (run_id,)).fetchone()
    if not row:
        raise RuntimeError('运行轨迹清单缺失')
    keys, parts = json.loads(zlib.decompress(row[1]))
    objects = {}
    for params, chunk in batches(keys):
        for identifier, key, content in db.execute(
                f'SELECT id,digest,content FROM trace_objects WHERE id IN ({params})', chunk):
            objects[identifier] = unpack(key, content)
    if len(objects) != len(keys):
        raise RuntimeError('运行轨迹内容缺失')
    raw = b''.join(part.encode() if isinstance(part, str) else objects[keys[part]] for part in parts)
    if digest(raw) != row[0]:
        raise RuntimeError('运行轨迹还原校验失败')
    return raw
