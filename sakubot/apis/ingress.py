"""Shared service request parsing and dispatch, independent of console auth."""
import json
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from sakubot.auth import require_admin
from sakubot.automation.events import TRIGGER_MAX_BYTES
from .serialization import encode


def response(body, status_code):
    return Response(status_code=status_code) if status_code in (204, 304) else JSONResponse(body, status_code=status_code)


def multi(pairs):
    return {k: v[0] if len(v) == 1 else v for k, v in pairs.items()}


async def parse(request):
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > TRIGGER_MAX_BYTES:
            raise HTTPException(413, '事件请求超过框架消息预算')
    kind = request.headers.get('content-type', '')
    mime = kind.split(';', 1)[0].strip().lower()
    try:
        query = multi(parse_qs(request.url.query, keep_blank_values=True, max_num_fields=1000))
        if mime == 'application/json' or mime.endswith('+json'):
            body = json.loads(content) if content else None
        elif mime == 'application/x-www-form-urlencoded':
            body = multi(parse_qs(content.decode('utf-8'), keep_blank_values=True, max_num_fields=1000))
        else:
            body = content.decode('utf-8', errors='replace')
        encode(body)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, '请求内容格式无效') from None
    payload = {'method': request.method, 'content_type': kind, 'query': query, 'body': body,
        'headers': {k: request.headers[k][:2048] for k in ('content-type', 'user-agent', 'origin', 'x-request-id', 'idempotency-key') if k in request.headers},
        'received_at': datetime.now(timezone.utc).isoformat()}
    if len(encode(payload).encode()) > TRIGGER_MAX_BYTES - 2048:
        raise HTTPException(413, '解析后的请求超过框架事件预算')
    return payload


async def receive(service, row, request):
    if not service.runtime.registry.loaded('apis') or service.runtime.scripts.stopping:
        raise HTTPException(503, 'API 服务尚未就绪')
    if not row['enabled'] or row['managed_by'] and not service.runtime.registry.loaded(row['managed_by']):
        raise HTTPException(404, '端点未启用')
    if row.get('expires_at') and row['expires_at'] <= time.time():
        raise HTTPException(410, '端点已过期')
    if request.method not in row['methods']:
        raise HTTPException(405, '请求方法未启用', headers={'Allow': ', '.join(row['methods'])})
    if row['require_auth']:
        require_admin(request.headers.get('authorization', ''), service.runtime.config.token)
    if row['mode'] == 'handler':
        return await row['_handler'](request)
    if row['mode'] == 'state_query':
        return {'items': [service.runtime.states.read(key) for key in row['state_ids']]}
    payload = await parse(request)
    if row['mode'] == 'state_update':
        data = payload['body']
        if not isinstance(data, dict) or 'value' not in data or set(data) - {'value', 'expected_version'}:
            raise HTTPException(400, '请求须包含 value，可选 expected_version')
        state = service.runtime.states.read(row['state_id'])
        if state['origin'] != 'manual':
            raise HTTPException(403, '仅可更新手动状态')
        if 'expected_version' in data and type(data['expected_version']) is not int:
            raise HTTPException(400, 'expected_version 须为整数')
        if 'expected_version' in data and data['expected_version'] != state['version']:
            raise HTTPException(409, '状态版本已变化')
        return service.runtime.states.update(state['id'], data['value'], by='api:' + row['id'], expected_version=data.get('expected_version'))
    payload = {**row.get('_event_fields', {}), **payload}
    legacy_receipt = row.get('_legacy_receipt')
    if legacy_receipt:
        previous = legacy_receipt(request.headers.get('idempotency-key', ''))
        if previous:
            return response(previous['body'], previous['status_code'])
    receipt = service.requests.accept(row, payload, request.headers.get('idempotency-key', ''))
    await service.requests.deliver(receipt['id'])
    result = await service.requests.wait(receipt['id'], request)
    return response(result['body'], result['status_code'])
