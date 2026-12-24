"""Framework-owned dynamic HTTP service infrastructure."""
from fastapi import HTTPException
from .catalog import Catalog
from .requests import Requests
from .ingress import receive


class APIService:
    def __init__(self, runtime):
        self.runtime = runtime
        # API keys were removed in favor of the management token.
        runtime.store.db.execute('DROP TABLE IF EXISTS api_keys')
        runtime.store.db.commit()
        self.catalog = Catalog(self)
        self.requests = Requests(self)

    async def dispatch(self, path, request):
        candidates = self.catalog.routes.get('/endpoints/' + path, [])
        if not candidates:
            raise HTTPException(404, '端点不存在')
        row = next((r for r in candidates if request.method in r['methods']), candidates[0])
        return await receive(self, row, request)

    async def legacy(self, owner, path, request):
        full = '/hooks/' + owner + '/' + path.strip('/')
        exact = self.catalog.aliases.get(full, [])
        if exact:
            return await receive(self, next((r for r in exact if request.method in r['methods']), exact[0]), request)
        for regex, converters, row in self.catalog.patterns:
            match = regex.fullmatch(full)
            if row['managed_by'] == owner and match and request.method in row['methods']:
                request.path_params.update({k: converters[k].convert(v) for k, v in match.groupdict().items()})
                return await receive(self, row, request)
        raise HTTPException(404, '插件接口不存在')

    def action(self, data):
        if not isinstance(data, dict):
            raise ValueError('端点操作须为对象')
        action = data.get('action', 'list')
        identifier = data.get('id', '')
        if action == 'list':
            return {'items': [self.catalog.public(r) for r in self.catalog.all()]}
        if action == 'get':
            from .documentation import document
            row = self.catalog.get(identifier)
            return {**self.catalog.public(row), 'requests': self.requests.history(identifier), 'documentation': document(self, row)}
        if action in ('create', 'update'):
            if action == 'update' and not identifier:
                raise ValueError('更新须提供端点 ID')
            return self.catalog.save(data.get('values', {}), identifier if action == 'update' else '')
        if action == 'delete':
            return self.catalog.delete(identifier)
        raise ValueError('操作无效')

    def references(self, state_id):
        return any(r.get('state_id') == state_id or state_id in r.get('state_ids', []) for r in self.catalog.all())
