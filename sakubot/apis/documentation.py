"""One source for endpoint details, downloadable OpenAPI and Agent docs."""


def state_schema(row):
    schema = {'type': {'json': None}.get(row['type'], row['type'])}
    if schema['type'] is None:
        schema = {}
    if row['values']:
        values = list(row['values'])
        if row['type'] in ('number', 'boolean'):
            import json
            try: values = [json.loads(k.lower() if row['type'] == 'boolean' else k) for k in values]
            except (ValueError, TypeError): pass
        schema['enum'] = values
    for key in ('minimum', 'maximum'):
        if row[key] is not None:
            schema[key] = row[key]
    return schema


def operation(service, row):
    mode = row['mode']
    result = {'summary': row['name'], 'description': row.get('description', ''),
        'tags': [row['managed_by'] or 'manual'], 'security': [{'BearerAuth': []}] if row['require_auth'] else [],
        'responses': {'200': {'description': '业务响应或状态结果'}, '400': {'description': '参数或状态类型无效'},
                      '401': {'description': '管理令牌不正确'}, '404': {'description': '端点未启用或不存在'},
                      '405': {'description': '请求方法未启用'}},
        'x-mode': mode, 'x-managed-by': row['managed_by']}
    if mode == 'event':
        result.update({'x-event-source': row['source'], 'x-response-mode': row['response_mode'],
                       'x-timeout-seconds': row['timeout']})
        result['parameters'] = [{'in': 'header', 'name': 'Idempotency-Key', 'required': False,
            'schema': {'type': 'string'}, 'description': '按端点在 24 小时内去重；同键不同内容返回 409'}]
        result['requestBody'] = {'content': {'application/json': {'schema': {}},
            'application/x-www-form-urlencoded': {'schema': {'type': 'object', 'additionalProperties': True}},
            'text/plain': {'schema': {'type': 'string'}}}}
        result['responses'].update({'202': {'description': '请求已持久接收，不代表业务完成'},
            '409': {'description': '幂等键冲突'}, '503': {'description': '处理方不可用、队列满或框架中断'},
            '504': {'description': '等待业务响应超时，业务可能继续执行'}})
        if row['response_mode'] == 'immediate':
            result['responses'][str(row['response_status'])] = {'description': '配置的即时响应',
                'content': {'application/json': {'example': row['response']}}}
    elif mode == 'state_update':
        state = service.runtime.states.read(row['state_id'])
        result['requestBody'] = {'required': True, 'content': {'application/json': {'schema': {
            'type': 'object', 'properties': {'value': state_schema(state), 'expected_version': {'type': 'integer'}},
            'required': ['value'], 'additionalProperties': False}}}}
        result['responses']['409'] = {'description': '状态版本已变化'}
        result['x-state-id'] = row['state_id']
    elif mode == 'state_query':
        result['x-state-ids'] = row['state_ids']
        result['responses']['200']['description'] = 'items 数组，包含 id、value、status、version、updated_at、expires_at；仅 valid 表示当前有效'
    return result


def document(service, row):
    from shlex import quote
    url = service.catalog.public(row)['url']
    command = 'curl -X ' + row['methods'][0] + ' ' + quote(url)
    if row['require_auth']:
        command += " -H 'Authorization: Bearer <管理令牌>'"
    if row['mode'] in ('event', 'state_update') and row['methods'][0] != 'GET':
        from .serialization import encode
        body = {'value': service.runtime.states.read(row['state_id'])['value']} if row['mode'] == 'state_update' else {}
        command += " -H 'Content-Type: application/json' --data " + quote(encode(body))
    return {'url': url, 'methods': row['methods'], 'curl': command,
            'authentication': 'Authorization: Bearer <管理令牌>' if row['require_auth'] else 'none / plugin credential',
            'operation': operation(service, row)}


def openapi(service):
    result = {'openapi': '3.1.0', 'info': {'title': 'SakuBot API 服务', 'version': '1.0'},
        'components': {'securitySchemes': {'BearerAuth': {'type': 'http', 'scheme': 'bearer'}}},
        'paths': {}}
    base = service.catalog.settings()['base_url']
    if base:
        result['servers'] = [{'url': base}]
    for row in service.catalog.all():
        for method in row['methods']:
            result['paths'].setdefault(row['route'], {})[method.lower()] = operation(service, row)
    return result
