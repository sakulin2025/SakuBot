"""Model tool discovery and loading operate on plugin/MCP groups only."""
import asyncio
import json
from collections import defaultdict

from .skill_search import lexical_score


def plugin_info(runtime, identifier):
    from .automation.documentation import plugin_directory
    name, description = runtime.registry.tool_sources.get(identifier, identifier), ''
    directory = plugin_directory(runtime, identifier)
    manifest = directory / 'plugin.json' if directory else None
    if manifest and manifest.is_file():
        try:
            data = json.loads(manifest.read_text())
            name, description = data.get('label') or name, data.get('description', '')
        except (OSError, ValueError):
            pass
    return name, description


async def prepare(runtime, invocation):
    """Present eager Agents' tools at request boundaries without creating leases."""
    registry = runtime.registry
    if not registry.eager_tools(invocation):
        return
    instance = invocation.instance
    if instance and (not instance.tools_enabled or
                     (instance.fork_source and not runtime.agents.get(instance.fork_source).tools_enabled)):
        return
    service = runtime.mcp
    await service.reconcile()
    if invocation._model_tools is None:
        async def wait_for_discovery(connection):
            try:
                await asyncio.wait_for(connection.attempted.wait(), connection.source.row['connect_timeout'] + 1)
            except TimeoutError:
                pass
        await asyncio.gather(*(wait_for_discovery(connection)
            for connection in list(service.connections.values())
            if service.allowed(connection.source, invocation) and service.effective_enabled(connection.source)))
    # Late discoveries and refreshed definitions enter only at the next request;
    # dispatch still checks the exact definitions actually sent to the model.
    registry.extend_model_tools(invocation, [tool.name for tool in registry.available(invocation)
                                            if tool.exposure != 'internal'])


def catalog(runtime, invocation, *, query='', kind='', limit=5):
    registry, mcp = runtime.registry, runtime.mcp
    groups, members = {}, defaultdict(list)
    for tool in registry.available(invocation):
        if tool.exposure == 'internal':
            continue
        if tool.plugin_id == 'mcp' and tool.group:
            continue
        members[tool.plugin_id].append(tool)
    visible = registry.visible_plugin_ids(invocation)
    skills = runtime.skills.catalog(visible)
    skill_groups = defaultdict(list)
    for skill in skills:
        if skill['plugin_id']:
            skill_groups[skill['plugin_id']].append(skill)
    for identifier in sorted(set(members) | set(skill_groups)):
        name, description = plugin_info(runtime, identifier)
        rows = skill_groups[identifier]
        description = description or '；'.join(row['description'] for row in rows) or '；'.join(tool.description for tool in members[identifier][:3])
        search_text = description + ' ' + ' '.join(tool.name + ' ' + tool.description for tool in members[identifier])
        score = lexical_score(query, identifier, name, search_text) if query else 1
        groups[('plugin', identifier)] = {'type': 'plugin', 'id': identifier, 'name': name,
            'description': description[:400], 'tool_count': len(members[identifier]),
            'skills': [row['id'] for row in rows], 'ready': True, 'score': round(score, 4)}
    if kind != 'mcp':
        from .discovery import offline
        for owner, label, status, rows, tools in offline(runtime, invocation):
            description = status.get('summary') or '；'.join(r['description'] for r in rows)
            content = ' '.join([description, status['reason'], *tools, *tools.values(),
                                *(r['id'] + ' ' + r['name'] + ' ' + ' '.join(r['entries']) for r in rows)])
            score = lexical_score(query, owner, label, content) if query else 1
            groups[('offline', owner)] = dict(type='plugin', id=owner, name=label, ready=False,
                description=description[:400], skills=[r['id'] for r in rows], tools=list(tools),
                tool_count=len(tools), score=round(score, 4), **status)
    for source in mcp.sources().values():
        if not mcp.allowed(source, invocation):
            continue
        connection = mcp.connections.get(source.id)
        tools = [item for item in (connection.catalog if connection else []) if connection.selected(item.name)]
        description = 'MCP：' + source.row['name']
        text = description + ' ' + ' '.join(item.name + ' ' + (item.description or '') for item in tools)
        score = lexical_score(query, source.id, source.row['name'], text) if query else 1
        groups[('mcp', source.id)] = {'type': 'mcp', 'id': source.id, 'name': source.row['name'],
            'description': description, 'tool_count': len(tools), 'skills': [],
            'ready': bool(connection and connection.ready), 'enabled': mcp.effective_enabled(source), 'score': round(score, 4)}
    items = [row for row in groups.values() if row['score'] > 0 and (not kind or row['type'] == kind)]
    items.sort(key=lambda row: (-row['score'], not row['ready'], row['type'], row['id']))
    return {'items': items[:limit], 'total': len(items), 'has_more': len(items) > limit}


async def load(runtime, invocation, kind, identifier, lifetime='wake'):
    runtime.tool_access.require_main(invocation)
    if invocation.origin != 'agent':
        raise ValueError('工具组加载仅用于 Agent 模型请求')
    runtime.tool_leases.validate(lifetime)
    registry = runtime.registry
    if kind == 'mcp':
        service = runtime.mcp
        source = service.source(identifier)
        if not service.allowed(source, invocation):
            raise ValueError('当前 Agent 无权访问此 MCP')
        name = source.row['name']
        registry.resolve_call(invocation, 'tool_load', {'type': kind, 'id': identifier, 'name': name})
        await service.reconcile()
        connection = service.connections.get(identifier)
        if not connection:
            raise ValueError('MCP 未启用或所属插件尚未就绪')
        try:
            await asyncio.wait_for(connection.attempted.wait(), source.row['connect_timeout'] + 1)
        except TimeoutError:
            raise RuntimeError(connection.error or 'MCP 首次发现尚未完成') from None
        if not service.allowed(source, invocation) or not service.effective_enabled(source):
            raise ValueError('MCP 授权或连接已撤销')
        if not connection.ready or not connection.client:
            raise RuntimeError(connection.error or 'MCP 尚未连接')
        tools = [tool for tool in registry.available(invocation) if tool.plugin_id == 'mcp'
                 and tool.group == source.group and tool.exposure != 'internal']
    elif kind == 'plugin':
        tools = [tool for tool in registry.available(invocation) if tool.plugin_id == identifier
                 and not (identifier == 'mcp' and tool.group) and tool.exposure != 'internal']
        if not tools and identifier not in registry.visible_plugin_ids(invocation):
            raise ValueError('插件不存在、不可用或当前 Agent 不可见')
        name, _ = plugin_info(runtime, identifier)
        registry.resolve_call(invocation, 'tool_load', {'type': kind, 'id': identifier, 'name': name})
    else:
        raise ValueError('工具组 type 仅支持 plugin 或 mcp')
    names = sorted(tool.name for tool in tools)
    registry.extend_model_tools(invocation, names)
    lease = runtime.tool_leases.grant(invocation, kind, identifier, names, lifetime)
    result = {'type': kind, 'id': identifier, 'name': name, 'loaded': names, 'tool_count': len(names),
              'effective': 'next_model_request', **lease}
    if kind == 'plugin':
        result['skills'] = [row['id'] for row in runtime.skills.catalog(registry.visible_plugin_ids(invocation)) if row['plugin_id'] == identifier]
        if not names:
            result['hint'] = '该插件通过技能提供业务函数，直接 skill_read 后 skill_tool 调用，无需加载工具组。'
    return result
