"""Import legacy profiles once, merging duplicate records created by the old importer."""
import json


def migrate(plugin):
    if plugin.config.get('voice_import_deduplicated'):
        return
    defaults = {**plugin.defaults('tts'), 'voice_id':'', 'tts_model':plugin.config['tts_model'],
                'clone_model':plugin.config['clone_model']}
    profiles = plugin.config.get('voices')
    if profiles is None:
        old = plugin.runtime.store.kv_get('speech:voices:v1', {})
        profiles = []
        for item in old.get('items', []):
            if item['model_id'] != plugin.tts_entry_id():
                continue
            values = {k:v for k,v in item.get('options', {}).items() if k in defaults}
            profiles.append({**defaults, **values, 'id':item['id'], 'name':item['name']})
        if not profiles:
            profiles = [{**defaults,'id':'mimo-default','name':'MiMo 默认音色'}]

    from sakubot.tts_voices import catalog
    state = catalog(plugin.runtime)
    selected = state['main_voice_id']
    # Keep a profile used by the current selection or a manual binding. Never
    # silently invalidate another caller's explicit reference to a provider ID.
    referenced = {v['voice_id'] for v in state['items'] if v['model_id'] == plugin.tts_entry_id()}
    selected_record = next((v for v in state['items'] if v['id'] == selected), None)
    selected_profile = selected_record['voice_id'] if selected_record and selected_record['model_id'] == plugin.tts_entry_id() else selected
    groups, untouched = {}, []
    for profile in profiles:
        identifier = profile['id']
        generated = identifier == 'main' or identifier == 'mimo-default' or identifier.startswith(('mimo-import-', 'mimo-voice-'))
        if not generated:
            untouched.append(profile)
            continue
        signature = json.dumps({key:profile.get(key, value) for key,value in defaults.items()}, sort_keys=True, ensure_ascii=False)
        groups.setdefault(signature, []).append(profile)

    merged = []
    for group in groups.values():
        current = next((v for v in group if v['id'] == selected_profile), None)
        canonical = current or next((v for v in group if v['id'] in referenced), None) or next(
            (v for v in group if v['id'].startswith('mimo-voice-')), group[0])
        canonical = dict(canonical)
        if canonical.get('voice_id'):
            try:
                canonical['name'] = plugin.voices.get(canonical['voice_id'])['name']
            except ValueError:
                canonical['name'] = 'MiMo 克隆音色'
        elif canonical['id'] == 'main' or canonical['id'].startswith('mimo-import-'):
            canonical['name'] = 'MiMo · ' + canonical['voice']
        merged.append(canonical)
        merged.extend(v for v in group if v['id'] != canonical['id'] and v['id'] in referenced)
    plugin.config['voices'] = merged + untouched
    plugin.config['voice_import_deduplicated'] = True
    plugin.config.save()
