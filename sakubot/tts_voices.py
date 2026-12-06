"""System voice declarations and manual model/voice bindings."""
import uuid

KEY = 'speech:voices:v2'


def catalog(runtime):
    data = runtime.store.kv_get(KEY)
    if data is not None:
        return data
    # Upgrade the previous profile store once. Plugin settings stay with plugins.
    legacy = runtime.store.kv_get('speech:voices:v1', {})
    manual_models = {m.id for m in runtime.config.settings.models}
    items = [{'id':v['id'], 'model_id':v['model_id'], 'voice_id':v.get('options', {}).get('voice') or 'alloy'}
             for v in legacy.get('items', []) if v['model_id'] in manual_models]
    main_id = next((v['id'] for v in legacy.get('items', []) if v['id'] == 'main'), '')
    if not legacy:
        model_id = runtime.config.settings.tts_model_id
        model = next((m for m in runtime.config.settings.models if m.id == model_id), None)
        if model:
            items.append({'id':'tts-' + uuid.uuid4().hex, 'model_id':model.id,
                          'voice_id':(model.speech.voice or 'alloy') if model.speech else 'alloy'})
            main_id = items[0]['id']
    data = {'items':items, 'main_voice_id':main_id}
    if not main_id:
        candidates = items + list(runtime.registry.managed_voices.values())
        preferred = [v for v in candidates if v['model_id'] == runtime.config.settings.tts_model_id]
        if preferred or len(candidates) == 1:
            data['main_voice_id'] = (preferred or candidates)[0]['id']
    runtime.store.kv_set(KEY, data)
    return data


def declare(runtime, owner, entries):
    """Replace one plugin's complete set of voice declarations."""
    records = {}
    manual = {v['id'] for v in runtime.store.kv_get(KEY, {}).get('items', [])}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {'id','name','model_id','voice_id'}:
            raise ValueError('音色声明字段无效')
        if any(not isinstance(entry.get(k), str) or not entry[k].strip() for k in ('id','model_id','voice_id')):
            raise ValueError('音色声明需要 ID、模型和音色 ID')
        identifier = entry['id']
        old = runtime.registry.managed_voices.get(identifier)
        if identifier in records or identifier in manual or old and old['managed_by'] != owner:
            raise ValueError('音色 ID 冲突')
        if runtime.config.managed_owners.get(entry['model_id']) != owner:
            raise ValueError('插件音色必须绑定本插件声明的模型')
        records[identifier] = {**entry, 'name':entry.get('name') or entry['voice_id'], 'managed_by':owner}
    registry = runtime.registry
    registry.managed_voices = {k:v for k,v in registry.managed_voices.items() if v['managed_by'] != owner} | records
    registry.revision = uuid.uuid4().hex


def get(runtime, identifier=''):
    data = catalog(runtime)
    identifier = identifier or data['main_voice_id']
    row = next((v for v in data['items'] if v['id'] == identifier), None) or runtime.registry.managed_voices.get(identifier)
    if row is None:
        raise ValueError('主音色未选择或指定音色不可用，请查询 speech_voices')
    return dict(row)


def resolve(runtime, invocation, identifier=''):
    from .speech import select_model
    row = get(runtime, identifier)
    provider, model = select_model(runtime, invocation, 'tts', row['model_id'])
    return row, provider, model


def listing(runtime, invocation=None):
    data = catalog(runtime)
    rows = data['items'] + list(runtime.registry.managed_voices.values())
    result = []
    for row in rows:
        item = {**row, 'name':row.get('name') or row['voice_id'], 'managed_by':row.get('managed_by', ''),
                'is_main':row['id'] == data['main_voice_id']}
        try:
            resolve(runtime, invocation, row['id'])
            item.update(available=True, reason='')
        except ValueError as exc:
            item.update(available=False, reason=str(exc))
        result.append(item)
    return result


def upsert(runtime, values, identifier=''):
    from .speech import select_model
    if not isinstance(values, dict) or set(values) != {'model_id','voice_id'}:
        raise ValueError('手动音色仅接受模型和音色 ID')
    if any(not isinstance(v, str) or not v.strip() for v in values.values()):
        raise ValueError('请选择模型并填写音色 ID')
    data = catalog(runtime)
    if identifier and not any(v['id'] == identifier for v in data['items']):
        raise ValueError('自管理音色不能在框架中编辑')
    select_model(runtime, None, 'tts', values['model_id'])
    row = {'id':identifier or 'tts-' + uuid.uuid4().hex, **values}
    data['items'] = [row if v['id'] == identifier else v for v in data['items']]
    if not identifier:
        data['items'].append(row)
    if not data['main_voice_id']:
        data['main_voice_id'] = row['id']
    runtime.store.kv_set(KEY, data)
    return row


def select_main(runtime, identifier):
    resolve(runtime, None, identifier)
    data = catalog(runtime)
    data['main_voice_id'] = identifier
    runtime.store.kv_set(KEY, data)
    return {'main_voice_id':identifier}


def delete(runtime, identifier):
    data = catalog(runtime)
    if identifier == data['main_voice_id']:
        raise ValueError('请先选择其他主音色')
    if not any(v['id'] == identifier for v in data['items']):
        raise ValueError('自管理音色不能在框架中删除')
    data['items'] = [v for v in data['items'] if v['id'] != identifier]
    runtime.store.kv_set(KEY, data)
    return {'deleted':True}


async def synthesize(runtime, invocation, text, identifier=''):
    from . import speech
    row, provider, model = resolve(runtime, invocation, identifier)
    speech.validate_text(text)
    result = await speech.run(runtime, invocation, provider, model, 'tts', text, voice_id=row['voice_id'])
    return {**result, 'voice_id':row['id'], 'model_id':model.id}
