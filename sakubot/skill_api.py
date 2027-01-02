from fastapi import Depends, Query, Request
from .management.body import read_body


def register_skill_api(app, authorize, runtime):
    auth = [Depends(authorize)]

    @app.get('/api/tool-groups', dependencies=auth)
    async def tool_groups(agent_id: str = 'main', query: str = '', type: str = '', limit: int = Query(30, ge=1, le=100)):
        from .plugin import Invocation
        from .tool_groups import catalog
        if type not in ('', 'plugin', 'mcp'):
            raise ValueError('工具组 type 仅支持 plugin 或 mcp')
        profile = runtime.agents.profile(agent_id)
        invocation = Invocation('group-catalog', runtime.main_target(), agent_id=agent_id,
                                persona_id=profile['effective_persona_id'], instance=runtime.agents.get(agent_id))
        return catalog(runtime, invocation, query=query, kind=type, limit=limit)

    def settings_view():
        saved = runtime.store.kv_get('skills:settings', {})
        models = [{'id': model.id, 'name': model.name or model.model_id}
                  for model in runtime.config.settings.model_entries()
                  if model.enabled and model.capabilities.embedding and model.embedding_dimensions
                  and any(p.id == model.provider_id and p.enabled for p in runtime.config.settings.providers)]
        try:
            _, model, _ = runtime.skills.searcher.route()
            effective, ready = model.id, True
        except ValueError:
            effective, ready = '', False
        return {'model_id': saved.get('model_id', ''), 'effective_model_id': effective, 'ready': ready, 'models': models}

    @app.get('/api/skills/settings', dependencies=auth)
    async def settings():
        return settings_view()

    @app.patch('/api/skills/settings', dependencies=auth)
    async def save_settings(request: Request):
        data = await read_body(request)
        if not isinstance(data, dict) or set(data) != {'model_id'} or not isinstance(data['model_id'], str):
            raise ValueError('技能检索配置无效')
        if data['model_id'] and data['model_id'] not in {item['id'] for item in settings_view()['models']}:
            raise ValueError('请选择可用向量模型')
        runtime.store.kv_set('skills:settings', data)
        return settings_view()

    @app.get('/api/skills/runs', dependencies=auth)
    async def runs(limit: int = Query(20, ge=1, le=100)):
        return {'items': runtime.store.rows('SELECT id,skill_id,entry,agent_id,parent_run,status,started,finished,version,error FROM skill_runs ORDER BY started DESC LIMIT ?', (limit,))}

    @app.get('/api/skills/runs/{run_id}', dependencies=auth)
    async def run_detail(run_id: str):
        row = runtime.store.one('SELECT * FROM skill_runs WHERE id=?', (run_id,))
        if row is None:
            raise ValueError('技能执行记录不存在')
        return row

    @app.get('/api/skills', dependencies=auth)
    async def catalog(query: str = ''):
        rows = runtime.skills.catalog()
        search = query.casefold()
        return {'items': [row for row in rows if search in (row['id'] + row['name'] + row['description']).casefold()],
            'errors': runtime.skills.errors}

    @app.get('/api/skills/{identifier}', dependencies=auth)
    async def read(identifier: str):
        return runtime.skills.read(identifier)

    @app.get('/api/skills/{identifier}/file', dependencies=auth)
    async def read_file(identifier: str, path: str, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500)):
        return runtime.skills.read_file(identifier, path, offset, limit)
