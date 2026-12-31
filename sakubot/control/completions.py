"""One durable receipt per submitting run and delivery policy."""
from collections import Counter

LABELS = {'done': '成功', 'failed': '失败', 'interrupted': '中断', 'cancelled': '取消'}


def ready_groups(store):
    # Project neither tool arguments nor potentially large or sensitive operation results.
    rows = store.rows("""SELECT id,run_id,action,status,title,
        json_extract(context,'$.send_result_to_source') AS deliver
        FROM system_operations WHERE json_extract(context,'$.notify')=1
        ORDER BY created,rowid""")
    groups = {}
    for row in rows:
        key = (row['run_id'] or row['id'], bool(row['deliver']))
        groups.setdefault(key, []).append(row)
    for (_, deliver), actions in groups.items():
        if all(item['status'] in LABELS for item in actions):
            yield deliver, actions


async def notify_completed(runtime):
    if not runtime.config.settings.ready():
        return
    store = runtime.store
    for deliver, actions in ready_groups(store):
        first = actions[0]
        counts = Counter(item['status'] for item in actions)
        if runtime.registry.loaded('system_control') and counts['cancelled'] != len(actions):
            summary = '，'.join(f'{label} {counts[key]}' for key, label in LABELS.items() if counts[key])
            meta = {'origin_run': first['run_id'], 'management_operations': [
                {'id': item['id'], 'action': item['action'], 'target': item['title'], 'status': item['status']}
                for item in actions]}
            if len(actions) == 1:
                meta['management_operation'] = first['id']
            by_action = Counter(item['action'] for item in actions)
            description = '、'.join(f'{action} × {count}' for action, count in by_action.items())
            await runtime.emit('wake', 'system_control',
                f'系统管理操作已结束，共 {len(actions)} 项，{summary}。{description}。'
                '用 wake_event_info 查看各项操作，再按需使用 system_operations 查询结果。',
                uid='management-result:' + first['id'], meta=meta,
                merge='correlated', group=first['run_id'] or first['id'],
                message_tail=[{'name':'source', 'source':'system_control', 'fields':[
                    {'key':'operation_status','label':'操作状态','value':summary}]}],
                send_result_to_source=deliver)
        # One transaction for the entire group. Retrying after emit reuses the first UID.
        with store.db:
            store.db.executemany("""UPDATE system_operations SET context=json_set(context,'$.notify',json('false'))
                WHERE id=?""", [(item['id'],) for item in actions])
