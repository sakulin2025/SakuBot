"""Search-only metadata. Never register archived declarations for execution."""
import json
import re
from pathlib import Path

import yaml

from .plugin_settings import configuration, declaration, missing

KEY = 'discovery:history'


def guidance(runtime, item):
    owner = item['name']
    state = item['state']
    reason = item['reason'] or '插件当前不可用'
    action = '请检查插件运行状态和日志'
    fields = []
    if state == 'removed':
        reason, action = '插件已移除', '请重新安装并启用插件'
    elif state == 'pending_configuration':
        spec = declaration(runtime, owner)
        fields = missing(spec, configuration(runtime, owner, spec)[0])
        reason = '未填写必填项：' + '、'.join(fields)
        action = '请在插件与工具 → ' + item['label'] + ' → 设置中填写并保存'
        for field in spec['fields']:
            if field['label'] not in fields:
                continue
            help_text = field.get('help') or field.get('description')
            if help_text:
                action += '。' + str(help_text)[:500]
            elif 'github' in field['label'].lower() and field['type'] == 'secret':
                action += '。在 GitHub Settings → Developer settings → Personal access tokens（https://github.com/settings/tokens）生成令牌，按任务授予最小权限'
        action += '。密钥仅由用户在设置中填写，勿在对话中索取或发送'
    if state != 'removed' and not item.get('selected') and not item.get('loaded'):
        if state == 'disabled':
            reason, action = '插件已停用', '请在插件与工具中启用插件'
        else:
            action += '，然后启用插件'
    return dict(available=False, state=state, reason=reason, remediation=action, missing_fields=fields)


def static_skills(runtime, owner, path):
    if path.is_symlink():
        return
    root = path / 'skills'
    if root.is_symlink() or not root.is_dir():
        return
    for directory in root.glob('*'):
        if directory.is_symlink() or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', directory.name):
            continue
        try:
            row = runtime.skills.metadata(owner, directory.name, directory)
        except (OSError, ValueError, yaml.YAMLError):
            continue
        yield {key: row[key] for key in ('id', 'name', 'description', 'keywords', 'plugin_id', 'source', 'version')} | {
            'entries': list(row['functions'])}


def remember(runtime, item, rows):
    owner = item['name']
    history = runtime.store.kv_get(KEY, {})
    previous = history.get(owner, {})
    skills = previous.get('skills', {})
    tools = previous.get('tools', {})
    skills.update({row['id']: row for row in rows})
    for tool in runtime.registry.tools.values():
        if tool.plugin_id != owner:
            continue
        if tool.exposure == 'internal':
            tools.pop(tool.name, None)
        else:
            tools[tool.name] = dict(audience=tool.audience, description=tool.description[:400])
    history[owner] = dict(label=item['label'], skills=skills, tools=tools)
    runtime.store.kv_set(KEY, history)


def snapshot(runtime, owner, path):
    try:
        _snapshot(runtime, owner, path)
    except Exception as exc:
        # Search history must not prevent loading or uninstalling an extension.
        runtime.store.log('warning', owner, 'discovery.snapshot.failed', data={'error': type(exc).__name__})


def _snapshot(runtime, owner, path):
    try:
        manifest = path / 'plugin.json' if path.is_dir() else path.with_suffix('.json')
        label = json.loads(manifest.read_text()).get('label') or owner
    except (OSError, ValueError):
        label = owner
    rows = runtime.skills.catalog({owner}) if runtime.registry.loaded(owner) else static_skills(runtime, owner, path)
    remember(runtime, dict(name=owner, label=label), [r for r in rows if r['plugin_id'] == owner])


def offline(runtime, inv):
    if not runtime.tool_access.enabled(inv):
        return
    registry = runtime.registry
    installed = {i['name']: i for i in registry.installed_catalog(discovery=True)}
    history = runtime.store.kv_get(KEY, {})
    owners = registry.authorized_plugin_ids(inv, candidates=set(installed) | set(history))
    live = {}
    for row in runtime.skills.catalog(owners & installed.keys()):
        live.setdefault(row['plugin_id'], {})[row['id']] = row
    for owner in sorted(owners & (installed.keys() | history.keys())):
        old = history.get(owner, {})
        item = installed.get(owner) or dict(name=owner, label=old['label'], state='removed', reason='')
        loaded = item.get('loaded')
        skills = dict(old.get('skills', {}))
        tools = dict(old.get('tools', {}))
        if loaded:
            current = live.get(owner, {})
            for tool in registry.tools.values():
                if tool.plugin_id == owner:
                    tools.pop(tool.name, None)
                    if not item['available'] and tool.exposure != 'internal':
                        tools[tool.name] = dict(audience=tool.audience, description=tool.description[:400])
            if item['available']:
                for key in current:
                    skills.pop(key, None)
            else:
                skills.update(current)
        elif owner in installed:
            skills.update({r['id']: r for r in static_skills(runtime, owner, Path(item['program_path']))})
        tools = {k: v['description'] for k, v in tools.items() if runtime.tool_access.allowed(inv, v['audience'])}
        if item.get('available'):
            if not skills and not tools:
                continue
            status = dict(available=False, state='removed', reason='当前版本已撤销该能力', remediation='请检查插件版本和设置')
        else:
            status = guidance(runtime, item)
            status['summary'] = str(item.get('summary') or '')[:400]
        yield owner, item['label'], status, list(skills.values()), tools


def unavailable_skills(runtime, inv):
    rows = [{**row, **status, 'plugin_name': label} for _, label, status, skills, _ in offline(runtime, inv)
            for row in skills]
    local = {r['id']: r for r in runtime.skills.catalog(set()) if not r['plugin_id']}
    previous = runtime.store.kv_get('discovery:local', {})
    if any(previous.get(key) != row for key, row in local.items()):
        runtime.store.kv_set('discovery:local', previous | local)
    rows.extend({**row, 'available': False, 'state': 'removed', 'reason': '本地技能已移除',
                 'remediation': '请恢复本地技能目录和 SKILL.md'}
                for key, row in previous.items() if key not in local)
    issues = {i['id']: i for i in runtime.skills.errors}
    for row in rows:
        if row['id'] in issues and row['state'] == 'removed':
            row.update(state='unavailable', reason=issues[row['id']]['error'], remediation='请检查技能文件')
    return rows
