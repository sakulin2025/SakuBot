"""Build and verify a separate SQLite database. Never modify the source database."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sakubot.trace_storage import SCHEMA, digest, pack_text, restore, write


def reader(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def source_row(task):
    path, rowid = task
    with closing(reader(path)) as source:
        run_id, raw = source.execute('SELECT id,CAST(trace AS BLOB) FROM runs WHERE rowid=?', (rowid,)).fetchone()
        return run_id, pack_text(raw)


def stage(db, run_id, packed):
    write(db, run_id, packed)
    db.execute('INSERT OR REPLACE INTO trace_stage VALUES (?,?)', (run_id, packed.projection))


def prepare(source, db, workers):
    db.executescript(SCHEMA)
    db.execute('CREATE TABLE IF NOT EXISTS trace_stage(run_id TEXT PRIMARY KEY, projection TEXT NOT NULL)')
    with closing(reader(source)) as src:
        if src.execute("SELECT 1 FROM sqlite_master WHERE name='trace_manifests'").fetchone():
            raise ValueError('Source already contains trace storage')
        done = {r[0] for r in db.execute('SELECT run_id FROM trace_stage')}
        keys = [(source, i) for i, k in src.execute('SELECT rowid,id FROM runs WHERE trace IS NOT NULL ORDER BY rowid')
                if k not in done]
    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(keys), 32):
            for run_id, packed in pool.map(source_row, keys[offset:offset+32]):
                stage(db, run_id, packed)
            db.commit()
            print('packed', min(offset+32, len(keys)), '/', len(keys), round(time.monotonic()-started, 1), flush=True)


def verify(source, db, workers):
    db.execute('CREATE TABLE IF NOT EXISTS trace_checks(run_id TEXT PRIMARY KEY, checksum BLOB, projection TEXT)')
    db.execute('DELETE FROM trace_checks')
    with closing(reader(source)) as src:
        for n, (key, raw) in enumerate(src.execute('SELECT id,CAST(trace AS BLOB) FROM runs WHERE trace IS NOT NULL'), 1):
            if restore(db, key) != raw:
                raise ValueError('Trace mismatch')
            db.execute('INSERT INTO trace_checks SELECT run_id,?,projection FROM trace_stage WHERE run_id=?',
                       (digest(raw), key))
            if n % 500 == 0:
                print('verified', n, flush=True)
    db.commit()
    print('verified total', db.execute('SELECT count(*) FROM trace_checks').fetchone()[0])


def finish(source, db, workers):
    """Reconcile a verified stage against the stopped service's final database."""
    db.execute('ATTACH DATABASE ? AS src', (source.resolve().as_uri() + '?mode=ro',))
    schema = db.execute("SELECT type,name,sql FROM src.sqlite_master WHERE sql IS NOT NULL ORDER BY rowid").fetchall()
    if any(name.startswith('sqlite_') or 'VIRTUAL TABLE' in sql.upper() for _, name, sql in schema):
        raise ValueError('Unsupported internal or virtual table')
    checked = dict(db.execute("""SELECT c.run_id,c.checksum FROM trace_checks c
        JOIN trace_manifests m ON m.run_id=c.run_id AND m.checksum=c.checksum
        JOIN trace_stage s ON s.run_id=c.run_id AND s.projection=c.projection"""))
    db.execute('BEGIN')
    changed = 0
    # Read fields following trace in the same pass. Separate queries for error
    # and summary would repeatedly traverse gigabytes of SQLite overflow pages.
    run_fields = ['rowid'] + ['"' + r[1].replace('"', '""') + '"' for r in db.execute(
        'PRAGMA src.table_info(runs)') if r[1] != 'trace']
    names = ','.join(run_fields)
    runs = []
    for row in db.execute(f'SELECT {names},CAST(trace AS BLOB) FROM src.runs ORDER BY rowid'):
        key, raw = row[run_fields.index('"id"')], row[-1]
        runs.append((*row[:-1], raw is None))
        if raw is not None and checked.get(key) != digest(raw):
            stage(db, key, pack_text(raw))
            if restore(db, key) != raw:
                raise ValueError('Changed trace mismatch')
            changed += 1
    total = sum(not r[-1] for r in runs)
    if total != db.execute('SELECT count(*) FROM trace_manifests').fetchone()[0]:
        raise ValueError('Run set changed, restart with a fresh snapshot')
    for kind, name, sql in schema:
        if kind != 'table':
            continue
        db.execute(sql)
        table = '"' + name.replace('"', '""') + '"'
        cols = ['"' + row[1].replace('"', '""') + '"' for row in db.execute(f'PRAGMA main.table_info({table})')]
        if 'WITHOUT ROWID' not in sql.upper():
            cols.insert(0, 'rowid')
        if name == 'runs':
            placeholders = ','.join('?' for _ in run_fields)
            db.executemany(f'INSERT INTO main.runs ({names},trace) VALUES ({placeholders},'
                           '(SELECT projection FROM trace_stage WHERE run_id=?))',
                           ((*r[:-1], r[run_fields.index('"id"')]) for r in runs))
            if db.execute(f'SELECT {names},trace IS NULL FROM main.runs ORDER BY rowid').fetchall() != runs:
                raise ValueError('Run metadata mismatch')
            continue
        fields = ','.join(cols)
        db.execute(f'INSERT INTO main.{table} ({fields}) SELECT {fields} FROM src.{table}')
        left = f'SELECT {fields} FROM main.{table}'
        right = f'SELECT {fields} FROM src.{table}'
        if (db.execute(f'{left} EXCEPT {right} LIMIT 1').fetchone() or
                db.execute(f'{right} EXCEPT {left} LIMIT 1').fetchone()):
            raise ValueError(f'Copy mismatch in {table}')
    for kind, name, sql in schema:
        if kind != 'table':
            db.execute(sql)
    for key in ('user_version', 'application_id'):
        value = db.execute(f'PRAGMA src.{key}').fetchone()[0]
        db.execute(f'PRAGMA main.{key}={value}')
    db.execute('DROP TABLE trace_stage')
    db.execute('DROP TABLE trace_checks')
    if db.execute('PRAGMA main.foreign_key_check').fetchone():
        raise ValueError('Foreign key check failed')
    if db.execute('PRAGMA main.integrity_check').fetchall() != [('ok',)]:
        raise ValueError('Integrity check failed')
    db.commit()
    print('verified traces', total, 'new or changed', changed, 'tables', sum(k == 'table' for k, _, _ in schema))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'verify', 'finish'])
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    os.umask(0o077)
    if args.source.resolve() == args.target.resolve():
        parser.error('Source and target must differ')
    with closing(sqlite3.connect(args.target, uri=True)) as db:
        db.execute('PRAGMA cache_size=-196608')
        db.execute('PRAGMA synchronous=NORMAL')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
            parser.error('Target must be a separate staging database')
        {'prepare': prepare, 'verify': verify, 'finish': finish}[args.action](args.source, db, args.workers)


if __name__ == '__main__':
    main()
