"""Endpoint definitions and plugin-owned, replaceable declarations."""
import copy
import json
import math
import re
import time
import uuid
from urllib.parse import urlsplit

from starlette.routing import compile_path
from .serialization import encode

METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
FIELDS = {'name', 'description', 'path', 'mode', 'methods', 'enabled', 'require_auth',
          'response_mode', 'response', 'response_status', 'timeout', 'state_id', 'state_ids'}


class Catalog:
    def __init__(self, service):
        self.service = service
        self.store = service.runtime.store
        self.managed = {}
        self.legacy = {}
        self.store.db.execute('CREATE TABLE IF NOT EXISTS api_endpoints(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
        self.store.db.commit()
        self.manual = {r['id']: json.loads(r['data']) for r in self.store.rows('SELECT * FROM api_endpoints')}
        for identifier, row in self.manual.items():
            if 'require_api_key' in row:
                row.setdefault('require_auth', row.pop('require_api_key'))
                self.store.execute('UPDATE api_endpoints SET data=? WHERE id=?', (encode(row), identifier))
        self.store.db.commit()
        self.reindex()

    def all(self):
        return [*self.manual.values(), *self.managed.values(), *self.legacy.values()]

    def get(self, identifier):
        row = self.by_id.get(identifier)
        if row is None:
            raise ValueError('端点不存在')
        return row

    def public(self, row):
        result = {k: copy.deepcopy(v) for k, v in row.items() if not k.startswith('_')}
        base = self.settings()['base_url']
        result['url'] = base + row['route'] if base else row['route']
        result['available'] = row['enabled'] and (not row.get('expires_at') or row['expires_at'] > time.time()) and (not row['managed_by'] or self.service.runtime.registry.loaded(row['managed_by']))
        return result

    def settings(self):
        return self.store.kv_get('api:settings', {'base_url': ''})

    def save_settings(self, data):
        if not isinstance(data, dict) or set(data) != {'base_url'} or not isinstance(data['base_url'], str):
            raise ValueError('地址设置无效')
        base = data['base_url'].strip().rstrip('/')
        if base:
            url = urlsplit(base)
            if url.scheme not in ('http', 'https') or not url.netloc or url.username or url.password or url.query or url.fragment:
                raise ValueError('对外地址须为不含凭据、查询或片段的 HTTP 地址')
        self.store.kv_set('api:settings', {'base_url': base})
        return self.settings()

    def normalize(self, data, old=None, owner=''):
        if not isinstance(data, dict):
            raise ValueError('端点字段无效')
        data = dict(data)
        if 'require_api_key' in data:
            data.setdefault('require_auth', data.pop('require_api_key'))
        if set(data) - FIELDS:
            raise ValueError('端点字段无效')
        row = {**(old or {}), **copy.deepcopy(data)}
        row.setdefault('name', '')
        row.setdefault('description', '')
        row.setdefault('path', '')
        row.setdefault('mode', 'event')
        for key in ('name', 'description', 'path'):
            if not isinstance(row[key], str):
                raise ValueError('名称、说明和路径须为文本')
        row['name'] = row['name'].strip()
        row['path'] = row['path'].strip('/')
        if not 1 <= len(row['name']) <= 100 or len(row['description']) > 4000:
            raise ValueError('名称须为 1～100 字，说明最多 4000 字')
        if not re.fullmatch(r'[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*', row['path']) or len(row['path']) > 300:
            raise ValueError('路径须由字母、数字、下划线、连字符及 / 组成')
        if row['mode'] not in ('event', 'state_update', 'state_query', *(['handler'] if owner else [])):
            raise ValueError('端点模式无效')
        row.setdefault('methods', ['GET'] if row['mode'] == 'state_query' else ['POST'])
        allowed = ['GET'] if row['mode'] == 'state_query' else ['POST', 'PUT', 'PATCH'] if row['mode'] == 'state_update' else METHODS
        if not isinstance(row['methods'], list) or not row['methods'] or any(m not in allowed for m in row['methods']):
            raise ValueError('请求方法不适用于所选模式')
        row['methods'] = list(dict.fromkeys(row['methods']))
        row.setdefault('enabled', True)
        row.setdefault('require_auth', not bool(owner))
        if type(row['enabled']) is not bool or type(row['require_auth']) is not bool:
            raise ValueError('启用和鉴权须为开关')
        row.setdefault('response_mode', 'immediate')
        row.setdefault('response', {'status': 'accepted'})
        row.setdefault('response_status', 202)
        row.setdefault('timeout', 10)
        if row['response_mode'] not in ('immediate', 'wait'):
            raise ValueError('响应策略无效')
        if type(row['response_status']) is not int or not 200 <= row['response_status'] <= 299:
            raise ValueError('即时响应状态码须为 200～299')
        if type(row['timeout']) not in (float, int) or not math.isfinite(row['timeout']) or not 0 < row['timeout'] <= 300:
            raise ValueError('等待时间须大于 0 且不超过 300 秒')
        encode(row['response'])
        row.setdefault('state_id', '')
        row.setdefault('state_ids', [])
        if not isinstance(row['state_id'], str) or not isinstance(row['state_ids'], list):
            raise ValueError('状态绑定格式无效')
        if row['mode'] == 'state_update':
            state = self.service.runtime.states.read(row['state_id'])
            if state['origin'] != 'manual':
                raise ValueError('仅可绑定手动状态')
        if row['mode'] == 'state_query':
            if not isinstance(row['state_ids'], list) or not row['state_ids'] or any(not isinstance(s, str) for s in row['state_ids']):
                raise ValueError('请至少选择一个状态')
            for key in row['state_ids']:
                self.service.runtime.states.read(key)
        row['managed_by'] = owner
        row['route'] = '/endpoints/' + ('plugins/' + owner + '/' if owner else 'manual/') + row['path']
        return row

    def save(self, data, identifier=''):
        old = self.get(identifier) if identifier else None
        if old and old['managed_by']:
            raise ValueError('自管理端点只读')
        row = self.normalize(data, old)
        row.update(id=identifier or uuid.uuid4().hex, source=old['source'] if old else '', updated_at=time.time())
        row['source'] = row['source'] or 'apis.request.' + row['id']
        for other in self.all():
            if other['id'] != row['id'] and other['route'] == row['route'] and set(other['methods']) & set(row['methods']):
                raise ValueError('路径与请求方法重复')
        self.store.execute('INSERT OR REPLACE INTO api_endpoints VALUES (?,?)', (row['id'], encode(row)))
        self.manual[row['id']] = row
        if not row['enabled']:
            self.service.requests.cancel_endpoint(row['id'], '端点已停用')
        self.changed()
        return self.public(row)

    def delete(self, identifier):
        row = self.get(identifier)
        if row['managed_by']:
            raise ValueError('自管理端点只读')
        self.service.requests.cancel_endpoint(identifier, '端点已删除')
        self.store.execute('DELETE FROM api_endpoints WHERE id=?', (identifier,))
        self.manual.pop(identifier, None)
        self.changed()
        return {'deleted': identifier}

    def declare(self, owner, entries):
        records = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('端点声明须为对象')
            if 'require_api_key' in entry:
                entry = dict(entry)
                entry.setdefault('require_auth', entry.pop('require_api_key'))
            if set(entry) - FIELDS - {'id', 'source', 'handler', 'event_fields', 'aliases', 'expires_at', 'legacy_receipt'}:
                raise ValueError('端点声明字段无效')
            local = entry.get('id', '')
            if not isinstance(local, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', local):
                raise ValueError('端点声明 ID 无效')
            identifier = owner + ':' + local
            if identifier in records:
                raise ValueError('端点声明 ID 重复')
            row = self.normalize({k:v for k,v in entry.items() if k in FIELDS}, owner=owner)
            source = entry.get('source') or 'api.' + local
            if isinstance(source, str) and not source.startswith(owner + '.'):
                source = owner + '.' + source
            row.update(id=identifier, source=source,
                       _handler=entry.get('handler'), _legacy_receipt=entry.get('legacy_receipt'),
                       _event_fields=entry.get('event_fields', {}),
                       aliases=entry.get('aliases', []), expires_at=entry.get('expires_at', 0))
            if not isinstance(row['_event_fields'], dict):
                raise ValueError('事件附加字段须为对象')
            encode(row['_event_fields'])
            if type(row['expires_at']) not in (float, int) or not math.isfinite(row['expires_at']) or row['expires_at'] < 0:
                raise ValueError('到期时间须为有效 Unix 秒或 0')
            if row['_legacy_receipt'] is not None and not callable(row['_legacy_receipt']):
                raise ValueError('旧幂等兼容处理须为函数')
            if row['mode'] == 'handler' and not callable(row['_handler']):
                raise ValueError('handler 模式须提供处理函数')
            if not isinstance(row['source'], str) or len(row['source']) > 512 or not re.fullmatch(r'[a-z][a-z0-9_@-]*\.[A-Za-z0-9_@.:-]+', row['source']):
                raise ValueError('事件来源无效')
            if not row['source'].startswith(owner + '.'):
                raise ValueError('事件来源须属于声明插件')
            if not isinstance(row['aliases'], list) or any(not isinstance(p, str) or not p.startswith('/hooks/' + owner + '/') or '?' in p or '#' in p or '..' in p for p in row['aliases']):
                raise ValueError('兼容入口须位于本插件的 /hooks/ 路径')
            row['_aliases'] = [(path, *compile_path(path)[::2]) for path in row['aliases']]
            for other in records.values():
                if (other['route'] == row['route'] or set(other['aliases']) & set(row['aliases'])) and set(other['methods']) & set(row['methods']):
                    raise ValueError('端点声明路径重复')
            records[identifier] = row
        old = {k:v for k,v in self.managed.items() if v['managed_by'] == owner}
        for key, row in old.items():
            if key not in records or not records[key]['enabled']:
                self.service.requests.cancel_endpoint(key, '插件端点已撤销或停用')
        self.managed = {k:v for k,v in self.managed.items() if v['managed_by'] != owner} | records
        self.changed()

    def register_legacy(self, owner, path, handler, methods):
        identifier = owner + ':hook:' + path + ':' + ','.join(sorted(methods))
        regex, _, converters = compile_path('/hooks/' + owner + path)
        self.legacy[identifier] = dict(id=identifier, name=owner + ' ' + path, description='插件自行验证服务凭据',
            mode='handler', methods=list(methods), path=path, route='/hooks/' + owner + path,
            aliases=[], managed_by=owner, enabled=True, require_auth=False, source='',
            response_mode='handler', _handler=handler, _aliases=[('/hooks/' + owner + path, regex, converters)])
        self.changed()

    def remove_owner(self, owner):
        for row in [*self.managed.values(), *self.legacy.values()]:
            if row['managed_by'] == owner:
                self.service.requests.interrupt(row['id'], '插件已卸载')
        self.managed = {k:v for k,v in self.managed.items() if v['managed_by'] != owner}
        self.legacy = {k:v for k,v in self.legacy.items() if v['managed_by'] != owner}
        self.changed()

    def changed(self):
        self.reindex()
        self.service.runtime.registry.revision = uuid.uuid4().hex
        self.service.runtime.live.publish('apis.changed')

    def reindex(self):
        self.by_id = {r['id']: r for r in self.all()}
        self.routes = {}
        self.aliases = {}
        self.patterns = []
        for row in self.by_id.values():
            self.routes.setdefault(row['route'], []).append(row)
            for path, regex, converters in row.get('_aliases', []):
                if '{' in path:
                    self.patterns.append((regex, converters, row))
                else:
                    self.aliases.setdefault(path, []).append(row)
