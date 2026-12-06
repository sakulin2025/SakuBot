"""Shared console/Agent actions; managed connection configuration is immutable here."""
import copy

from .configuration import public, validate
from .connection import alias
from .management import SECTIONS


def source_row(service, source):
    connection = service.connections.get(source.id)
    row = copy.deepcopy(source.row) if source.owner else public(source.row)
    page = next((page for page in service.runtime.registry.page_manifest() if page['plugin_id'] == source.owner_id), None)
    paused = bool(source.owner and service.overrides.get(source.id, {}).get('paused', False))
    row.update(managed_by=source.owner_id if source.owner else '', editable=not source.owner,
               deletable=not source.owner, ownership=(page['title'] if page else source.owner_id) + ' · 自管理' if source.owner else '手动',
               management_url=page['route'] if page and source.owner else '', management_tool=source.management_tool,
               declared_enabled=source.row['enabled'], enabled=source.row['enabled'] and not paused,
               framework_tools=service.overrides.get(source.id, {}).get('tools', '*') if source.owner else source.row['tools'],
               status=connection.status if connection else ('框架已暂停' if paused else '连接中' if service.effective_enabled(source) else '已停用'),
               error=connection.error if connection else '', protocol=connection.protocol if connection else '',
               tool_count=len(connection.catalog) if connection and connection.ready else 0,
               ready=bool(connection and connection.ready))
    if connection:
        row.update(connection.diagnostic_state())
    else:
        row.update(phase='queued' if service.effective_enabled(source) else 'stopped',
                   progress='等待连接调度' if service.effective_enabled(source) else '',
                   stderr_tail='', hint='', exit_code=None, timed_out=False,
                   started_at=None, phase_started_at=None, deadline_at=None,
                   elapsed_seconds=0, next_retry_at=None)
    return row


def state(service):
    sources = service.sources()
    tools = []
    for connection in service.connections.values():
        if sources.get(connection.source.id) is not connection.source or not connection.ready:
            continue
        for item in connection.catalog:
            tools.append({'id': alias(connection.source.id, item.name), 'name': item.name,
                          'server': connection.row['name'], 'server_id': connection.source.id,
                          'alias': alias(connection.source.id, item.name), 'enabled': connection.selected(item.name),
                          'managed_by': connection.source.owner_id if connection.source.owner else '',
                          'description': item.description or '', 'parameters': item.input_schema})
    return {'revision': service.revision, 'title': 'MCP', 'sections': SECTIONS,
            'data': {'servers': [source_row(service, source) for source in sources.values()], 'tools': tools},
            'error': service.error}


async def action(service, payload):
    if not isinstance(payload, dict):
        raise ValueError('请求必须为对象')
    async with service.lock:
        if payload.get('revision') != service.revision:
            raise ValueError('MCP 配置已变化，请刷新后重试')
        section, operation = payload.get('section'), payload.get('action')
        key, command = payload.get('key'), payload.get('command')
        old_rows, old_overrides = copy.deepcopy(service.rows), copy.deepcopy(service.overrides)
        try:
            if section == 'tools' and operation == 'command' and command == 'toggle':
                found = next(((connection, item) for connection in service.connections.values() for item in connection.catalog
                              if alias(connection.source.id, item.name) == key), None)
                if found is None:
                    raise ValueError('工具已变化，请刷新')
                connection, item = found
                enabled = connection.selected(item.name)
                if connection.source.owner:
                    if not connection.base_selected(item.name):
                        raise ValueError('工具已被所属插件停用，请通过插件管理')
                    policy = service.overrides.setdefault(connection.source.id, {})
                    excluded = policy.setdefault('excluded_tools', [])
                    if not enabled:
                        from .configuration import names
                        allowed = names(policy.get('tools', '*'))
                        if '*' not in allowed:
                            policy['tools'] = '\n'.join(sorted(allowed | {item.name}))
                else:
                    row = next(row for row in service.rows if row['id'] == connection.source.id)
                    excluded = row['excluded_tools']
                    if not enabled:
                        from .configuration import names
                        selected = names(row['tools'])
                        if '*' not in selected:
                            row['tools'] = '\n'.join(sorted(selected | {item.name}))
                if enabled:
                    if item.name not in excluded:
                        excluded.append(item.name)
                elif item.name in excluded:
                    excluded.remove(item.name)
                service.save()
                service.sync_manual()
                if connection.source.owner:
                    connection.sync_tools()
            elif section == 'servers':
                source = service.sources().get(key)
                if operation == 'save':
                    if source and source.owner:
                        raise ValueError('插件自管理的 MCP 连接不可在框架中编辑，请使用 ' + (source.management_tool or source.owner_id))
                    previous = next((row for row in service.rows if row['id'] == key), None)
                    if key and previous is None:
                        raise ValueError('服务器已删除，请刷新')
                    row = validate(payload.get('value'), previous)
                    if not key and row['id'] in service.sources():
                        raise ValueError('MCP 连接 ID 重复')
                    service.rows = [row if item['id'] == key else item for item in service.rows] if previous else [*service.rows, row]
                    service.save()
                    service.sync_manual()
                elif operation == 'remove':
                    if source is None:
                        raise ValueError('MCP 连接不存在')
                    if source.owner:
                        raise ValueError('插件自管理的 MCP 连接不可在框架中删除，请使用 ' + (source.management_tool or source.owner_id))
                    service.rows = [row for row in service.rows if row['id'] != key]
                    service.save()
                    service.sync_manual()
                elif operation == 'command' and source:
                    if command == 'set_tools':
                        selected = (payload.get('value') or {}).get('tools')
                        if not isinstance(selected, str):
                            raise ValueError('tools 须为逐行工具原名，* 为全部')
                        if source.owner:
                            service.overrides.setdefault(key, {}).update(tools=selected, excluded_tools=[])
                        else:
                            row = next(row for row in service.rows if row['id'] == key)
                            row.update(tools=selected, excluded_tools=[])
                        service.save()
                        service.sync_manual()
                    elif command == 'refresh':
                        connection = service.connections.get(key)
                        if connection:
                            connection.refresh.set()
                    elif command in ('toggle', 'connect', 'disconnect', 'reconnect'):
                        enabled = not source_row(service, source)['enabled'] if command == 'toggle' else command != 'disconnect'
                        if source.owner:
                            if enabled and not source.row['enabled']:
                                raise ValueError('连接已被所属插件停用，请使用 ' + (source.management_tool or source.owner_id))
                            service.overrides.setdefault(key, {})['paused'] = not enabled
                        else:
                            next(row for row in service.rows if row['id'] == key)['enabled'] = enabled
                        service.save()
                        service.sync_manual()
                        if command == 'reconnect':
                            service.retire(key)
                    else:
                        raise ValueError('操作不存在')
                else:
                    raise ValueError('操作不存在')
            else:
                raise ValueError('操作不存在')
        except BaseException:
            service.rows, service.overrides = old_rows, old_overrides
            service.sync_manual()
            raise
        await service.reconcile()
        return service.state()
