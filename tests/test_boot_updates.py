import base64
import hashlib
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from sakubot import overlay
from sakubot.boot_updates import BootUpdates


class BootTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.boot = BootUpdates(self.data)
        self.addCleanup(self.boot.cleanup)
        self.key = Ed25519PrivateKey.generate()
        pub = self.data / 'key'
        pub.write_bytes(self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.enterContext(patch.object(overlay, 'PUBLIC_KEY', pub))
        self.image = {'runtime_version': 2, 'runtime_fingerprint': 'sha256:' + 'a'*64}
        self.enterContext(patch.object(overlay, 'read_image_runtime_info', return_value=self.image))
        self.sql('CREATE TABLE original(x)')
        self.first = 'a'*32
        self.bundle(self.first, '99.1.0')

    def sql(self, query):
        db = sqlite3.connect(self.boot.db)
        try:
            result = db.execute(query).fetchall()
            db.commit()
            return result
        finally:
            db.close()

    def bundle(self, identifier, version, extra=None):
        folder = self.boot.root / identifier
        folder.mkdir(parents=True)
        package = folder / overlay.ASSET
        with zipfile.ZipFile(package, 'w') as archive:
            for name in overlay.REQUIRED:
                archive.writestr(name, 'test')
            if extra:
                archive.writestr(extra, 'unsafe')
        data = {**self.image, 'schema_version': 1, 'version': version, 'tag': 'v'+version,
                'min_runtime_version': 2, 'overlay': {'name': overlay.ASSET,
                'size': package.stat().st_size, 'sha256': hashlib.sha256(package.read_bytes()).hexdigest()}}
        data['signature'] = base64.b64encode(self.key.sign(overlay.canonical(data))).decode()
        (folder / 'manifest.json').write_text(json.dumps(data))

    def test_recreation_and_interrupted_migration(self):
        self.assertEqual(self.boot.select(self.first), '99.1.0')
        self.boot.confirm()
        self.boot.cleanup()
        second = 'b'*32
        self.bundle(second, '99.2.0')
        self.assertEqual(self.boot.select(second), '99.2.0')
        self.sql('DROP TABLE original')
        recovered = BootUpdates(self.data)
        self.addCleanup(recovered.cleanup)
        self.assertEqual(recovered.select(), '99.1.0')
        self.assertEqual(self.sql('SELECT * FROM original'), [])
        self.assertFalse(recovered.snapshot.exists())

    def test_damaged_current_uses_previous(self):
        self.boot.select(self.first)
        self.boot.confirm()
        second = 'b'*32
        self.bundle(second, '99.2.0')
        self.boot.select(second)
        self.boot.confirm()
        (self.boot.root / second / overlay.ASSET).write_bytes(b'broken')
        self.assertEqual(self.boot.select(), '99.1.0')

    def test_signed_traversal_rejected(self):
        self.bundle('c'*32, '99.2.0', 'sakubot/../../escaped')
        self.assertEqual(self.boot.select('c'*32), '')
        self.assertFalse(self.boot.state.get('trial'))

    def test_wrong_runtime_and_tampering(self):
        file = self.boot.root / self.first / 'manifest.json'
        data = json.loads(file.read_text())
        with patch.object(overlay, 'read_image_runtime_info', return_value=None):
            with self.assertRaises(ValueError):
                overlay.verify(data)
        with self.assertRaises(ValueError):
            overlay.verify({**data, 'min_runtime_version': 1})
        self.image['runtime_version'] = 1
        self.assertEqual(self.boot.select(self.first), '')
