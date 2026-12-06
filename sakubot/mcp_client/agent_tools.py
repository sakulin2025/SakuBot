"""Discover, configure and explicitly expose MCP tools in the current invocation."""
import asyncio

from ..plugin import Tool, object_schema
from .actions import source_row
from .connection import alias


def source_info(service, source):
    row = source_row(service, source)
    return {key: row[key] for key in ('id', 'name', 'transport', 'enabled', 'status', 'error',
            'managed_by', 'management_tool', 'editable', 'deletable', 'tool_count', 'ready',
            'phase', 'phase_started_at', 'started_at', 'deadline_at', 'elapsed_seconds', 'next_retry_at',
            'progress', 'timed_out', 'exit_code', 'stderr_tail', 'hint') if key in row}


def register(service):
    registry = service.runtime.registry
    registry.add(Tool('mcp_servers', '查询当前 Agent 可用的 MCP 管道与所属插件。访问设备时优先使用已配置、可用且能满足任务的 MCP；可用 mcp_tools 加载工具，能力不足时再创建 SSH 会话。',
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
        'details 使用 name、transport(stdio/streamable-http)、url 或 command、args_json(JSON数组字符串)、cwd、env_json/headers_json(JSON对象字符串)、allowed_agents、tools、超时字段。'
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
            if invocation.origin != 'agent':
                raise ValueError('本轮工具加载仅用于 Agent 模型调用')
            await service.reconcile()
        connection = service.connections.get(identifier)
        if action == 'load':
            if not connection:
                raise ValueError('MCP 连接已停用或所属插件尚未就绪')
            try:
                await asyncio.wait_for(connection.attempted.wait(), source.row['connect_timeout'] + 1)
            except TimeoutError:
                raise RuntimeError(connection.error or ('MCP 尚未就绪：' + connection.diagnostic_state().get('progress', '请查询连接状态'))) from None
            if not connection.ready or not connection.client:
                raise RuntimeError(connection.error or 'MCP 未连接，请查询状态')
        selected = arguments.get('names') or []
        items = [item for item in (connection.catalog if connection and connection.ready else []) if connection.selected(item.name)]
        if selected:
            unknown = set(selected) - {item.name for item in items}
            if unknown:
                raise ValueError('工具不存在或未启用：' + ', '.join(sorted(unknown)))
            items = [item for item in items if item.name in selected]
        if action == 'load':
            aliases = [alias(identifier, item.name) for item in items]
            service.runtime.registry.extend_model_tools(invocation, aliases)
            return {'server_id': identifier, 'loaded': aliases}
        return {'server': source_info(service, source), 'tools': [
            {'name': item.name, 'function': alias(identifier, item.name), 'description': item.description or ''} for item in items]}

    registry.add(Tool('mcp_tools', '列出或显式加载 MCP 工具。先查询 mcp_servers 或 action=list 获取真实 server_id 和原始工具名；'
        'action=load 会等待连接首次发现完成，把 names 指定的原始工具名加入本轮后续工具列表，names 省略则加载该源全部已启用工具。'
        '权限和工具开关仍即时检查；不会执行远端工具，也不会重放失败调用。',
        object_schema({'action': {'type': 'string', 'enum': ['list', 'load']}, 'server_id': {'type': 'string'},
                       'names': {'type': 'array', 'items': {'type': 'string'}}}), tools, plugin_id='mcp'))
