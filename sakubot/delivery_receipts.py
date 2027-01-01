"""Safe projection of main conversation attempts, including fixed reply targets."""
import asyncio

SCOPE = "(action GLOB 'conversation.*' OR (action GLOB 'adapter:*' AND id GLOB 'response:*:*'))"
RESPONSE = """CASE WHEN action GLOB 'adapter:*' THEN substr(id,10,length(rtrim(id,'0123456789'))-10)
    WHEN json_valid(params) THEN json_extract(params,'$.response_id') END"""
REASONS = {'unsupported': '会话源不支持该消息类型', 'unavailable': '会话源不可用',
           'superseded': '回复位置已变更', 'failed': '投递失败', 'uncertain': '远端结果未知，请勿自动重发',
           'pending': '等待投递适配器处理', 'sending': '正在投递'}


def records(store, *, response_id='', source_id='', status='', limit=20, offset=0):
    if not 1 <= limit <= 100 or not 0 <= offset < 2**63:
        raise ValueError('分页参数无效')
    clauses, values = [SCOPE], []
    for field, value in ((RESPONSE, response_id), ('target', source_id), ('status', status)):
        if value:
            clauses.append(field + '=?')
            values.append(value)
    rows = store.rows(f"""SELECT id AS delivery_id, at, target AS source_id, status, error AS reason,
        {RESPONSE} AS response_id,
        CASE WHEN action GLOB 'adapter:*' THEN CAST(substr(id,length(rtrim(id,'0123456789'))+1) AS INTEGER)
             WHEN json_valid(params) THEN json_extract(params,'$.part_index') END AS part_index,
        CASE WHEN json_valid(params) THEN json_extract(params,'$.type') END AS type
        FROM deliveries WHERE {' AND '.join(clauses)} ORDER BY at DESC,rowid DESC LIMIT ? OFFSET ?""",
        (*values, limit + 1, offset))
    for row in rows:
        row['reason'] = row['reason'] or REASONS.get(row['status'], '')
    return {'items': rows[:limit], 'has_more': len(rows) > limit}


async def receipt(runtime, response_id, parts, outcome):
    page = records(runtime.store, response_id=response_id, limit=50)
    if outcome == 'queued':
        # A fixed reply target uses the persistent adapter worker. Never replay it.
        for _ in range(30):
            if not any(r['status'] in ('pending', 'sending') for r in page['items']):
                break
            await asyncio.sleep(.1)
            page = records(runtime.store, response_id=response_id, limit=50)
        outcome = None
    attempts = list(reversed(page['items']))
    for row in attempts:
        if row['status'] != 'pending':
            continue
        try:
            key = runtime.deliveries.resolve(row['source_id'])
            availability = runtime.deliveries.adapters[key]['availability']()
            if not availability.get('available', True):
                row['reason'] = str(availability.get('reason') or '目标暂不可用')[:300]
        except ValueError:
            row['reason'] = '等待匹配投递适配器'
        except Exception:
            row['reason'] = '暂时无法获取适配器状态'
    latest = {r['part_index']: r for r in attempts}
    states = {r['status'] for r in latest.values()}
    reason = ''
    if outcome:
        status, reason = outcome
    elif len(states) == 1 and len(latest) == parts:
        status = next(iter(states))
    elif 'sent' in states:
        status = 'partial'
    elif 'uncertain' in states or len(latest) < parts:
        status = 'uncertain'
    elif states & {'pending', 'sending'}:
        status = 'pending'
    else:
        status = 'failed'
    if status != 'sent' and not reason:
        reason = next((r['reason'] for r in latest.values() if r['reason']), REASONS.get(status, ''))
    return {'submitted': True, 'response_id': response_id, 'parts': parts, 'status': status,
            'delivered': status == 'sent', 'reason': reason, 'attempts': attempts, 'has_more': page['has_more']}
