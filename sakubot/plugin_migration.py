"""Move verified market bindings and their live references to flat publisher-qualified IDs."""
import ast
import hashlib
import json
import re

from .components import PACKAGE_ID
from .plugin_build import SOURCES_KEY, load_sources
from .store import encode


def _scripts(root, db, ref, owners, states, undo):
    from .automation.repository import atomic
    from .automation.bindings import version

    def write(path, value):
        previous = path.read_text() if path.exists() else None
        undo.append(lambda: atomic(path, previous) if previous is not None else path.unlink(missing_ok=True))
        atomic(path, value)

    for key, raw in db.execute('SELECT id,data FROM automation_bindings').fetchall():
        row = json.loads(raw)
        source = ref(row['source'])
        if source != row['source']:
            row['source'] = source
            row['version'] = version(row)
            db.execute('UPDATE automation_bindings SET data=? WHERE id=?', (encode(row), key))
    for key, raw in db.execute('SELECT id,data FROM automation_scripts').fetchall():
        row = json.loads(raw)
        folder = root / 'scripts' / key
        if not re.fullmatch('[a-zA-Z0-9_-]{1,64}', key) or not re.fullmatch('[a-f0-9]{32}', row['version']):
            raise ValueError('脚本版本路径无效')
        code = (folder / 'revisions' / (row['version'] + '.py')).read_text()
        changed = dict(row)
        if row.get('tool_plugins') is not None:
            changed['tool_plugins'] = [owners.get(v, v) for v in row['tool_plugins']]
        changed['event_sources'] = [ref(v) for v in row.get('event_sources', [])]
        # Keep unrelated literals (including hostnames), comments and previous revisions intact.
        references = set(row.get('event_sources', [])) | states
        lines = code.encode().splitlines(keepends=True)
        substitutions = []
        for node in ast.walk(ast.parse(code)):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            old = node.value
            if old not in references or old == ref(old) or node.lineno != node.end_lineno:
                continue
            literal = ast.get_source_segment(code, node)
            if literal in (repr(old), json.dumps(old)):
                substitutions.append((node.lineno - 1, node.col_offset, node.end_col_offset, ref(old)))
        for line, start, end, value in sorted(substitutions, reverse=True):
            lines[line] = lines[line][:start] + repr(value).encode() + lines[line][end:]
        if not substitutions and row == changed:
            continue
        code = b''.join(lines).decode()
        ast.parse(code)
        digest = hashlib.sha256((code + encode(changed)).encode()).hexdigest()[:32]
        changed['version'] = digest
        write(folder / 'revisions' / (digest + '.py'), code)
        write(folder / 'revisions' / (digest + '.json'), encode(changed))
        write(folder / 'main.py', code)
        write(folder / 'script.json', encode(changed))
        db.execute('UPDATE automation_scripts SET data=? WHERE id=?', (encode(changed), key))


def migrate(config, store, sources=None, *, conversion=None, undo=None):
    if sources is None:
        sources = load_sources(store)
    if undo is None:
        undo = []
    owners = {}
    for name, record in list(sources.items()):
        if not isinstance(record, dict) or (name != conversion if conversion else '@' in name):
            continue
        binding = record.get('marketplace') or {}
        package = binding.get('package_id', '')
        if '/' in package:
            publisher, _, short = package.partition('/')
            package = short + '@' + publisher
        if not re.fullmatch(PACKAGE_ID, package) or package.partition('@')[0] != name.partition('@')[0]:
            continue
        if package == name:
            continue
        if package in sources:
            raise ValueError('已有同名插件来源：' + package)
        if binding:
            binding['package_id'] = package
        owners[name] = package
        sources[package] = sources.pop(name)
    if not owners:
        return

    def ref(value):
        if not isinstance(value, str):
            return value
        if value.startswith('states.changed.'):
            return 'states.changed.' + ref(value[len('states.changed.'):])
        name = re.split('[.:]', value, maxsplit=1)[0]
        return owners.get(name, name) + value[len(name):] if name != value else value

    def mapped(values, mapping):
        result = {mapping(k): v for k, v in values.items()}
        if len(result) != len(values):
            raise ValueError('插件引用迁移冲突')
        return result

    def conditions(row):
        for rule in row.get('state_conditions', []):
            rule['state_id'] = ref(rule['state_id'])

    root, db = config.root, store.db
    moves = []
    for old, new in owners.items():
        for suffix in ('.py', '.json'):
            path = root / 'plugins' / (old + suffix)
            if path.exists():
                moves.append((path, path.with_name(new + suffix)))
        for folder in ('plugins', 'plugin_data'):
            moves.append((root / folder / old, root / folder / new))
        for item in (root / 'skill_data').glob(old + '.*'):
            moves.append((item, item.with_name(ref(item.name))))
    for src, dst in moves:
        if src.is_symlink() or dst.is_symlink() or src.exists() and dst.exists():
            raise ValueError('插件目录迁移冲突：' + dst.name)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    def put(key, value):
        db.execute('INSERT INTO kv(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, encode(value)))

    with db:
        put(SOURCES_KEY, sources)
        hooks = store.kv_get('plugins:legacy-hooks', {})
        put('plugins:legacy-hooks', {**{k: owners.get(v,v) for k,v in hooks.items()}, **owners})
        for key, raw in db.execute("SELECT key,value FROM kv WHERE key LIKE 'tool-group-leases:%'").fetchall():
            leases = json.loads(raw)
            for old, new in owners.items():
                if 'plugin:' + old in leases:
                    if 'plugin:' + new in leases:
                        raise ValueError('目标插件工具授权冲突')
                    leases['plugin:' + new] = {**leases.pop('plugin:' + old), 'id': new}
                    put(key, leases)
        history = store.kv_get('discovery:history', {})
        for old, new in owners.items():
            if old in history:
                item = history.pop(old)
                item['skills'] = {ref(k): {**v, 'id': ref(k), 'plugin_id': new}
                                  for k,v in item.get('skills', {}).items()}
                history[new] = item
                put('discovery:history', history)
        state = store.kv_get('preinstalled:state')
        if state:
            for field in ('ids', 'repository_ids'):
                if field in state:
                    state[field] = [owners.get(v, v) for v in state[field]]
            put('preinstalled:state', state)
        for key, in db.execute("SELECT key FROM kv WHERE key NOT LIKE 'automation:%'").fetchall():
            for prefix in ('agent:history:', 'agent:pending:', 'tool-group-leases:', 'skill:state:', 'api:count:', ''):
                if key.startswith(prefix):
                    target = prefix + ref(key[len(prefix):])
                    if target != key:
                        db.execute('UPDATE kv SET key=? WHERE key=?', (target, key))
                    break
        for key in ('conversation.current', 'conversation.last_wake_source'):
            value = store.kv_get(key)
            if value:
                put(key, ref(value))
        for key in ('conversation.source_trust', 'conversation.source_last_used', 'conversation.source_fallback', 'control:plugin_inventory'):
            value = store.kv_get(key)
            if value:
                put(key, mapped(value, (lambda k: owners.get(k, k)) if key.startswith('control:') else ref))
        personas = store.kv_get('personas', {})
        for row in personas.values():
            if row.get('visible_plugins') is not None:
                row['visible_plugins'] = [owners.get(v, v) for v in row['visible_plugins']]
        if personas:
            put('personas', personas)
        states = {row[0] for row in db.execute('SELECT id FROM system_states')} if 'system_states' in tables else set()
        for old, new in owners.items():
            for table, field, sep in [('system_states','id','.'), ('system_state_history','id','.'),
                                       ('system_state_outbox','id','.'), ('api_requests','endpoint',':'),
                                       ('api_requests','source','.'), ('skill_vectors','skill_id','.')]:
                if table in tables:
                    db.execute(f'UPDATE {table} SET {field}=?||substr({field},?) WHERE substr({field},1,?)=?',
                               (new, len(old)+1, len(old)+1, old+sep))
            if 'system_states' in tables:
                db.execute('UPDATE system_states SET owner=? WHERE owner=?', (new, old))
            if 'deliveries' in tables:
                db.execute("UPDATE deliveries SET action=replace(action,?,?) WHERE status='pending' AND instr(action,?)=1",
                           ('adapter:'+old+'.','adapter:'+new+'.','adapter:'+old+'.'))
        if 'system_state_outbox' in tables:
            for state in states:
                if ref(state) != state:
                    db.execute("UPDATE system_state_outbox SET data=json_set(data,'$.id',id) WHERE id=?", (ref(state),))
        for table in ('arrangement_settings', 'arrangements', 'timer_sources'):
            if table in tables:
                for key, raw in db.execute(f'SELECT id,data FROM {table}').fetchall():
                    row = json.loads(raw)
                    conditions(row)
                    if row != json.loads(raw):
                        db.execute(f'UPDATE {table} SET data=? WHERE id=?', (encode(row), key))
        if 'api_endpoints' in tables:
            for key, raw in db.execute('SELECT id,data FROM api_endpoints').fetchall():
                row = json.loads(raw)
                if row.get('state_id'):
                    row['state_id'] = ref(row['state_id'])
                if row.get('state_ids'):
                    row['state_ids'] = [ref(v) for v in row['state_ids']]
                if row != json.loads(raw):
                    db.execute('UPDATE api_endpoints SET data=? WHERE id=?', (encode(row), key))
        if 'automation_scripts' in tables:
            _scripts(root, db, ref, owners, states, undo)
        if hasattr(config, 'settings'):
            settings = config.settings.model_copy(deep=True)
            settings.plugins = [owners.get(v, v) for v in settings.plugins]
            for attr in ('agent_settings','conversation_source_trust','conversation_source_tool_events','conversation_source_fallback'):
                setattr(settings, attr, mapped(getattr(settings, attr), ref))
            if settings.arrangement_schedule:
                conditions(settings.arrangement_schedule.data)
            config.save(settings, require_ready=False)
        # A restart before SQLite commits repeats the same idempotent file moves.
        for src, dst in moves:
            if src.exists():
                src.rename(dst)
                undo.append(lambda src=src, dst=dst: dst.rename(src))


def refresh_endpoints(runtime):
    if hasattr(runtime, 'apis'):
        catalog = runtime.apis.catalog
        catalog.manual = {row['id']:json.loads(row['data']) for row in runtime.store.rows('SELECT * FROM api_endpoints')}
        catalog.reindex()


def convert(runtime, sources, name, rollback):
    """Record only rows touched by synchronous migration, never restore a whole live DB."""
    config, db = runtime.config, runtime.store.db
    previous = config.settings
    undo = []
    tables = {'kv', 'system_states', 'system_state_history', 'system_state_outbox',
              'api_requests', 'skill_vectors', 'deliveries', 'arrangement_settings',
              'arrangements', 'timer_sources', 'api_endpoints', 'automation_scripts', 'automation_bindings'}
    tables.intersection_update(row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    changes = []

    def remember(table, rowid, *values):
        changes.append((table, rowid, values))

    def restore():
        with db:
            for table, rowid, values in reversed(changes):
                if values:
                    placeholders = ','.join('?' for _ in values)
                    db.execute(f'INSERT OR REPLACE INTO {table}(rowid,{columns[table]}) VALUES (?,{placeholders})',
                               (rowid, *values))
                else:
                    db.execute('DELETE FROM kv WHERE rowid=?', (rowid,))
        config.save(previous, require_ready=False)
        runtime.model.settings = previous
        refresh_endpoints(runtime)

    columns = {}
    db.create_function('record_migration', -1, remember)
    try:
        for table in tables:
            fields = [r[1] for r in db.execute(f'PRAGMA table_info({table})')]
            columns[table] = ','.join(f'"{f}"' for f in fields)
            values = ','.join(f'old."{f}"' for f in fields)
            db.execute(f"""CREATE TEMP TRIGGER journal_{table} BEFORE UPDATE ON {table}
                           BEGIN SELECT record_migration('{table}',old.rowid,{values}); END""")
        db.execute("""CREATE TEMP TRIGGER journal_insert AFTER INSERT ON kv
                      BEGIN SELECT record_migration('kv',new.rowid); END""")
        try:
            migrate(config, runtime.store, sources, conversion=name, undo=undo)
        except BaseException:
            config.save(previous, require_ready=False)
            raise
        rollback.callback(restore)
        runtime.model.settings = config.settings
        refresh_endpoints(runtime)
    finally:
        for fn in undo:
            rollback.callback(fn)
        for table in tables | {'insert'}:
            db.execute(f'DROP TRIGGER IF EXISTS temp.journal_{table}')
        db.create_function('record_migration', -1, None)
