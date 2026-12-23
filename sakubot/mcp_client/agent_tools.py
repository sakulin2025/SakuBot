"""Discover, configure and explicitly expose MCP tools in the current invocation."""
import asyncio

from ..plugin import Tool, object_schema
from .actions import source_row


def source_info(service, source):
    row = source_row(service, source)
    return {key: row[key] for key in ('id', 'name', 'transport', 'enabled', 'status', 'error',
            'managed_by', 'management_tool', 'editable', 'deletable', 'tool_count', 'ready',
            'phase', 'phase_started_at', 'started_at', 'deadline_at', 'elapsed_seconds', 'next_retry_at',
            'progress', 'timed_out', 'exit_code', 'stderr_tail', 'hint') if key in row}


def register(service):
    registry = service.runtime.registry
    registry.add(Tool('mcp_servers', '查询当前 Agent 可用的 MCP 管道与所属插件。访问设备时优先使用已配置、可用且能满足任务的 MCP；主智能体可按需加载，插件智能体的可见工具自动提供。能力不足时再创建 SSH 会话。',
                      object_schema(), service.servers, plugin_id='mcp'))

    async def manage(invocation, arguments):
        action = arguments.get('action', 'list')
        identifier = arguments.get('server_id', '')
        if action == 'list':
            return {'revision': service.revision, 'servers': service.state()['data']['servers']}
        if action == 'get':
            return {'revision': service.revision, 'server': source_row(service, service.source(identifier))}
        if action not in ('add', 'update', 'remove', 'connect', 'disconnect', 'reconnect', 'refresh', 'set_tools'):
            raise ValueError('MCP 管理动作无效')
        if action == 'add' and identifier:
            raise ValueError('add 请将自定义 ID 放在 details.id 中，server_id 留空')
        payload = {'revision': arguments.get('revision') or service.revision, 'section': 'servers',
                   'key': identifier, 'value': arguments.get('details') or {}}
        if action in ('add', 'update'):
            payload['action'] = 'save'
            if action == 'update' and not identifier:
                raise ValueError('update 需要 server_id')
        elif action == 'remove':
            payload['action'] = 'remove'
        else:
            payload.update(action='command', command=action)
        result = await service.action(payload)
        return {'revision': result['revision'], 'servers': result['data']['servers']}

    registry.add(Tool('mcp_manage', '管理框架手动 MCP 连接：list/get/add/update/remove/connect/disconnect/reconnect/refresh/set_tools。'
        '插件自管理连接只能查询、启停、重连和刷新，配置请交给返回的 management_tool。'
        'details 使用 name、transport(stdio/streamable-http/sse)、url 或 command、args_json(JSON数组字符串)、cwd、env_json/headers_json(JSON对象字符串)、allowed_agents、tools、超时字段。SSE 使用完整事件流端点 URL（如 /sse），由服务提供消息提交端点。'
        '新增默认停用；需要立即连接时设 enabled=true。空密钥字段保留，{} 字符串清空。先查询实际 ID，已有配置直接复用，结果隐藏凭据。set_tools 使用 details.tools 设置逐行工具原名或 *，插件来源只收紧范围。'
        '连接后使用 mcp_tools(action="load") 在本轮加载工具。',
        object_schema({'action': {'type': 'string', 'enum': ['list', 'get', 'add', 'update', 'remove', 'connect', 'disconnect', 'reconnect', 'refresh', 'set_tools']},
                       'server_id': {'type': 'string'}, 'details': {'type': 'object'}, 'revision': {'type': 'string'}}),
        manage, plugin_id='mcp', audience='main'))

    async def tools(invocation, arguments):
        action = arguments.get('action', 'list')
        identifier = arguments.get('server_id', '')
        if not identifier:
            if action != 'list':
                raise ValueError('加载工具需要实际 server_id')
            return await service.servers(invocation, {})
        source = service.source(identifier)
        if not service.allowed(source, invocation):
            raise ValueError('当前 Agent 无权访问此 MCP 源')
        if action not in ('list', 'load'):
            raise ValueError('工具动作仅支持 list/load')
        if action == 'load':
            from ..tool_groups import load
            return await load(service.runtime, invocation, 'mcp', identifier, arguments.get('lifetime', 'wake'))
        connection = service.connections.get(identifier)
        items = [item for item in (connection.catalog if connection and connection.ready else []) if connection.selected(item.name)]
        query = arguments.get('query', '').casefold()
        if query:
            items = [item for item in items if query in (item.name + ' ' + (item.description or '')).casefold()]
        offset, limit = arguments.get('offset', 0), arguments.get('limit', 10)
        info = source_info(service, source)
        return {'server': {key: info[key] for key in ('id', 'name', 'enabled', 'ready', 'status', 'tool_count') if key in info},
            'total': len(items), 'has_more': offset + limit < len(items),
            'next_offset': offset + limit if offset + limit < len(items) else None, 'tools': [
            {'name': item.name, 'function': connection.function_name(item.name), 'description': (item.description or '')[:400]}
            for item in items[offset:offset + limit]]}

    from sakubot.tool_leases import lifetime_schema
    registry.add(Tool('mcp_tools', '按 MCP 服务器分页查看工具目录，或 action=load 将当前授权的工具定义整组提供给后续模型请求，lifetime 与 tool_load 相同。常规发现优先 tool_search(type="mcp")、tool_load(type="mcp",id=...)。加载只控制定义呈现，不执行或授权工具；已知名称和参数可直接调用，不必先加载。',
        object_schema({'action': {'type': 'string', 'enum': ['list', 'load']}, 'server_id': {'type': 'string'},
                       'query': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0},
                       'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}, 'lifetime': lifetime_schema()}), tools, plugin_id='mcp', audience='main'))
