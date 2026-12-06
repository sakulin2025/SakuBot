"""Persistent user-defined properties on the existing state store."""
import json
import math
import uuid

from fastapi import HTTPException
from sakubot.store import encode

SPEC = ('name', 'type', 'values', 'minimum', 'maximum', 'description')


def restore(service):
    for row in service.db.execute("SELECT id,spec FROM system_states WHERE owner='states'").fetchall():
        spec = json.loads(row['spec'])
        if spec.get('origin') == 'manual':
            declare(service, row['id'], spec)


def declare(service, identifier, spec):
    service.declare('states', identifier.split('.', 1)[1], spec['name'], **{k:spec[k] for k in SPEC if k != 'name'}, access='readwrite')
    spec = {**spec, 'access': 'readwrite', 'origin': 'manual'}
    service.declarations[identifier] = spec
    with service.db:
        service.db.execute('UPDATE system_states SET spec=? WHERE id=?', (encode(spec), identifier))


def save(service, data, identifier=''):
    if not isinstance(data, dict) or set(data) - {*SPEC, 'value', 'expected_version'}:
        raise ValueError('手动状态字段无效')
    old = service.read(identifier) if identifier else None
    if old and old['origin'] != 'manual':
        raise ValueError('插件状态声明不能编辑')
    if old and data.get('expected_version') is not None and data['expected_version'] != old['version']:
        raise HTTPException(409, '状态版本已变化')
    spec = {k: data.get(k, old[k] if old else default) for k, default in
            [('name', ''), ('type', 'string'), ('values', {}), ('minimum', None), ('maximum', None), ('description', '')]}
    if not isinstance(spec['name'], str) or not 1 <= len(spec['name'].strip()) <= 100:
        raise ValueError('名称须为 1～100 字')
    spec['name'] = spec['name'].strip()
    if spec['type'] not in ('string', 'number', 'boolean', 'json') or not isinstance(spec['values'], dict):
        raise ValueError('状态类型或枚举无效')
    if not isinstance(spec['description'], str):
        raise ValueError('说明须为文本')
    for key in ('minimum', 'maximum'):
        if spec[key] is not None and (type(spec[key]) not in (int, float) or not math.isfinite(spec[key])):
            raise ValueError('数值范围无效')
    if spec['minimum'] is not None and spec['maximum'] is not None and spec['minimum'] > spec['maximum']:
        raise ValueError('最小值不能大于最大值')
    if 'value' in data or old and old['status'] == 'valid':
        service.validate_value(spec, data['value'] if 'value' in data else old['value'])
    identifier = identifier or 'states.manual_' + uuid.uuid4().hex
    declare(service, identifier, spec)
    if old and any(old[k] != spec[k] for k in SPEC):
        with service.db:
            service.db.execute('UPDATE system_states SET version=version+1 WHERE id=?', (identifier,))
    if 'value' in data:
        service.update(identifier, data['value'], by='manual')
    service.runtime.live.publish('states.changed')
    return service.read(identifier)


def delete(service, identifier):
    row = service.read(identifier)
    if row['origin'] != 'manual':
        raise ValueError('插件状态不能删除')
    if service.runtime.apis.references(identifier):
        raise ValueError('状态仍被 API 端点引用，请先解除引用')
    # Publish invalidation and preserve history/outbox before removing the property.
    service.declarations.pop(identifier, None)
    with service.db:
        service.db.execute('UPDATE system_states SET active=0 WHERE id=?', (identifier,))
        service.reconcile(identifier, by='manual')
        service.db.execute('DELETE FROM system_states WHERE id=?', (identifier,))
    service.runtime.live.publish('states.changed')
    return {'deleted': identifier}
