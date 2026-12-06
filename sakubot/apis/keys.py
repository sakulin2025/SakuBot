"""Permanent service credentials, deliberately absent from the tool registry."""
import hashlib
import secrets
import time
import uuid

from fastapi import HTTPException


class Keys:
    def __init__(self, store):
        self.store = store
        store.db.execute('CREATE TABLE IF NOT EXISTS api_keys(id TEXT PRIMARY KEY,name TEXT NOT NULL,digest TEXT NOT NULL,prefix TEXT NOT NULL,created REAL NOT NULL)')
        store.db.commit()

    def list(self):
        return self.store.rows('SELECT id,name,prefix,created FROM api_keys ORDER BY created DESC')

    def create(self, name):
        name = self.name(name)
        key = 'saku_' + secrets.token_urlsafe(32)
        row = dict(id=uuid.uuid4().hex, name=name, prefix=key[:12], created=time.time())
        self.store.execute('INSERT INTO api_keys VALUES (?,?,?,?,?)',
                           (row['id'], name, hashlib.sha256(key.encode()).hexdigest(), row['prefix'], row['created']))
        return {**row, 'key': key}

    @staticmethod
    def name(name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ValueError('名称须为 1～100 字')
        return name.strip()

    def rename(self, identifier, name):
        if not self.store.one('SELECT id FROM api_keys WHERE id=?', (identifier,)):
            raise HTTPException(404, 'Key 不存在')
        self.store.execute('UPDATE api_keys SET name=? WHERE id=?', (self.name(name), identifier))
        return {'ok': True}

    def delete(self, identifier):
        self.store.execute('DELETE FROM api_keys WHERE id=?', (identifier,))
        return {'deleted': identifier}

    def authorize(self, request):
        raw = request.headers.get('x-api-key', '')
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if not raw or not self.store.one('SELECT id FROM api_keys WHERE digest=?', (digest,)):
            raise HTTPException(401, 'API Key 无效')
