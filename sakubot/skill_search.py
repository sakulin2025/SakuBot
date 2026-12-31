"""Hybrid skill retrieval with a persistent embedding cache and lexical fallback."""
import asyncio
import hashlib
import json
import re
from collections import OrderedDict

from .store import encode


def tokens(value):
    value = value.casefold()
    words = re.findall(r'[a-z0-9_-]+|[\u3400-\u9fff]+', value)
    return set(words) | {word[i:i + 2] for word in words if re.search(r'[\u3400-\u9fff]', word)
                         for i in range(len(word) - 1)}


def lexical_score(query, identifier, name, description, keywords=()):
    text = ' '.join((identifier, name, description, *keywords)).casefold()
    terms = tokens(query)
    overlap = len(terms & tokens(text)) / max(1, len(terms))
    exact = query.casefold() in text
    named = query.casefold() in (identifier + ' ' + name).casefold()
    return overlap + (2 if exact else 0) + (3 if named else 0)


class SkillSearch:
    def __init__(self, skills):
        self.skills, self.runtime = skills, skills.runtime
        self.lock = asyncio.Lock()
        self.queries = OrderedDict()
        self.runtime.store.execute('''CREATE TABLE IF NOT EXISTS skill_vectors (
            skill_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, text_hash TEXT NOT NULL, vector TEXT NOT NULL)''')

    def route(self):
        selected = self.runtime.store.kv_get('skills:settings', {}).get('model_id')
        if not selected:
            selected = self.runtime.config.settings.memory_model_id()
        provider, model = self.runtime.config.settings.selected_embedding_model(selected)
        if not provider or not model or not model.embedding_dimensions:
            raise ValueError('未配置可用向量模型，已使用关键词检索')
        signature = hashlib.sha256(encode([provider.id, provider.api_base, model.id, model.model_id,
            model.embedding_dimensions, model.extra_body]).encode()).hexdigest()
        return provider, model, signature

    async def semantic(self, query, rows):
        async with self.lock:
            provider, model, signature = self.route()
            vectors, pending = {}, []
            for row in rows:
                text = '\n'.join([row['name'], row['description'], ' '.join(row['keywords']), ' '.join(row['entries'])])
                digest = hashlib.sha256(text.encode()).hexdigest()
                cached = self.runtime.store.one('SELECT * FROM skill_vectors WHERE skill_id=?', (row['id'],))
                if cached and cached['fingerprint'] == signature and cached['text_hash'] == digest:
                    vector = json.loads(cached['vector'])
                    if len(vector) == model.embedding_dimensions:
                        vectors[row['id']] = vector
                        continue
                pending.append((row['id'], text, digest))
            for start in range(0, len(pending), 16):
                batch = pending[start:start + 16]
                embedded = await self.runtime.model.embed(provider, model, [item[1] for item in batch])
                if self.route()[2] != signature or any(len(v) != model.embedding_dimensions for v in embedded):
                    raise ValueError('向量模型或维度已变更，已使用关键词检索')
                for (identifier, _, digest), vector in zip(batch, embedded):
                    self.runtime.store.execute('INSERT OR REPLACE INTO skill_vectors VALUES (?,?,?,?)',
                                              (identifier, signature, digest, encode(vector)))
                    vectors[identifier] = vector
            key = (signature, query)
            if key not in self.queries:
                vector = (await self.runtime.model.embed(provider, model, [query]))[0]
                if self.route()[2] != signature or len(vector) != model.embedding_dimensions:
                    raise ValueError('向量模型或维度已变更，已使用关键词检索')
                self.queries[key] = vector
            self.queries.move_to_end(key)
            while len(self.queries) > 128:
                self.queries.popitem(last=False)
            target = self.queries[key]
            return {identifier: sum(a * b for a, b in zip(vector, target)) for identifier, vector in vectors.items()}

    async def search(self, query, visible, *, mode='hybrid', limit=5, extra=()):
        query = query.strip()
        if not query or len(query) > 2000 or mode not in ('keyword', 'semantic', 'hybrid') or type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError('检索需要 1～2000 字查询、有效模式及 1～20 条结果上限')
        rows = self.skills.catalog(visible) + list(extra)
        lexical = {row['id']: lexical_score(query, row['id'], row['name'], row['description'], [*row['keywords'], *row['entries'], row.get('plugin_name', '')]) for row in rows}
        semantic, warning = {}, ''
        if mode != 'keyword' and rows:
            try:
                semantic = await asyncio.wait_for(self.semantic(query, rows), timeout=60)
            except Exception as exc:
                warning = str(exc) if isinstance(exc, ValueError) else '语义检索暂不可用，已使用关键词检索'
                self.runtime.store.log('warning', 'skills', 'skill.search.fallback', data={'error': type(exc).__name__})
        effective = mode if semantic else 'keyword'
        scored = []
        for row in rows:
            lex, sem = lexical[row['id']], semantic.get(row['id'], 0)
            if effective == 'keyword':
                score = lex
            elif effective == 'semantic':
                score = sem
            else:
                score = lex + max(0, sem)
            if (effective == 'keyword' and lex <= 0) or (effective != 'keyword' and lex <= 0 and sem < 0.2):
                continue
            scored.append({**row, 'score': round(score, 4), 'keyword_score': round(lex, 4),
                           **({'semantic_score': round(sem, 4)} if semantic else {})})
        scored.sort(key=lambda row: (-row['score'], row['id']))
        return {'items': scored[:limit], 'total': len(scored), 'mode': effective, 'requested_mode': mode,
                'has_more': len(scored) > limit, **({'warning': warning} if warning else {})}
