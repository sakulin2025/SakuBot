import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sakubot import trace_storage as traces
from sakubot.event_log import wake_detail
from sakubot.store import Store, encode


class TraceStorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.db = self.store.db
        self.addCleanup(self.db.close)
        messages = [{'role': 'user', 'content': '原始文字' * 500}] * 3
        request = {'step': 7, 'body': {'messages': messages, 'tools': [{'name': 'test'}]},
                   'message_sources': [{'kind': 'wake', 'event_id': 1}, {'kind': 'temporary'},
                                       {'kind': 'wake', 'event_id': 2}],
                   'message_tails': [{'omitted': ['time']}, None, None]}
        self.trace = {'agent_id': 'main', 'messages': messages,
                      'api_requests': [request, dict(request, step=8)]}
        for key in ('a', 'b'):
            self.store.execute("INSERT INTO runs(id,started,event_id,status,trace) VALUES (?,1,1,'done',?)",
                               (key, encode(self.trace)))

    def test_mixed_and_wakes(self):
        expected = [wake_detail(self.store, 'a', i) for i in (1, 2, 3)]
        self.store.save_trace('a', self.trace)
        with patch.object(traces, 'restore', side_effect=AssertionError):
            self.assertEqual(expected, [wake_detail(self.store, 'a', i) for i in (1, 2, 3)])
        for key in ('a', 'b'):
            self.assertEqual(self.store.run_record(key)['trace'], encode(self.trace))
        self.store.save_trace('a', {'api_requests': []})
        self.assertEqual(wake_detail(self.store, 'a')['request_state'], 'not_submitted')

    def test_shared_objects_and_replace(self):
        count = lambda: self.db.execute('SELECT count(*) FROM trace_objects').fetchone()[0]
        self.store.save_trace('a', self.trace)
        n = count()
        self.store.save_trace('b', self.trace)
        self.assertEqual(n, count())
        self.store.save_trace('a', {})
        self.assertEqual(self.store.run_record('b')['trace'], encode(self.trace))
        self.store.save_trace('b', {})
        self.assertEqual(0, count())

    def test_atomic_and_corruption(self):
        self.store.save_trace('a', self.trace, 'old')
        self.db.execute("CREATE TRIGGER fail BEFORE UPDATE ON trace_manifests BEGIN SELECT raise(ABORT,'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.save_trace('a', {'messages': ['different']}, 'new')
        self.assertEqual(self.store.run_record('a')['summary'], 'old')
        self.assertEqual(self.store.run_record('a')['trace'], encode(self.trace))
        self.db.execute('DELETE FROM trace_objects')
        with self.assertRaises(RuntimeError):
            self.store.run_record('a')

    def test_noncanonical(self):
        for raw in (b'{ "a": 1, "a": 2 }', b'invalid', b'{"number":1.00}', b''):
            traces.write(self.db, 'x', traces.pack_text(raw))
            self.assertEqual(raw, traces.restore(self.db, 'x'))

    def test_compression_persists_without_losing_requests(self):
        from types import SimpleNamespace
        from sakubot.compression import Compression
        self.store.save_trace('a', self.trace)
        inv = SimpleNamespace(run_id='a', metadata={'compressions': [{'status': 'done'}]})
        Compression.persist(SimpleNamespace(runtime=SimpleNamespace(store=self.store)), inv)
        self.assertEqual(json.loads(self.store.run_record('a')['trace']), {**self.trace, **inv.metadata})

    def test_final_sync(self):
        import runpy
        migration = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/migrate-traces.py'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'original.db'
            src = sqlite3.connect(path)
            self.addCleanup(src.close)
            src.executescript("""
                CREATE TABLE runs(id TEXT PRIMARY KEY, trace TEXT);
                CREATE TABLE extra(data BLOB);
                INSERT INTO extra(rowid,data) VALUES (9,X'00FF');
                INSERT INTO runs VALUES ('a','{}'),('b',' { } '),('empty',NULL);
            """)
            db = sqlite3.connect(':memory:', uri=True)
            self.addCleanup(db.close)
            db.executescript(traces.SCHEMA + 'CREATE TABLE trace_stage(run_id TEXT PRIMARY KEY,projection TEXT)')
            for key, raw in src.execute('SELECT id,CAST(trace AS BLOB) FROM runs WHERE trace IS NOT NULL'):
                migration['stage'](db, key, traces.pack_text(raw))
            db.commit()
            migration['verify'](path, db, 1)
            src.executescript("""UPDATE runs SET trace='{"new":1}' WHERE id='a';
                                 INSERT INTO runs VALUES ('c','[]');""")
            migration['finish'](path, db, 1)
            self.assertEqual(db.execute('SELECT rowid,data FROM extra').fetchone(), (9, b'\x00\xff'))
            for key, raw in src.execute('SELECT id,CAST(trace AS BLOB) FROM runs WHERE trace IS NOT NULL'):
                self.assertEqual(traces.restore(db, key), raw)
