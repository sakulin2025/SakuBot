"""Separate plugin selections from MCP source selections in team personas."""
from sakubot.personas import managed_persona
from sakubot.components import optional_ids


def migrate(plugin, member):
    persona = member.get('persona')
    if not isinstance(persona, dict):
        return member
    sources = plugin.runtime.mcp.sources()
    plugins = {row['name'] for row in plugin.runtime.registry.installed_catalog()}
    selected = persona.get('visible_plugins')
    misplaced = [item for item in (selected or []) if item in sources and item not in plugins]
    updated = dict(persona)
    if misplaced:
        updated['visible_plugins'] = [item for item in selected if item not in misplaced]
        if 'visible_mcp' not in updated:
            updated['visible_mcp'] = misplaced
    updated.setdefault('visible_mcp', None)
    return {**member, 'persona': updated}


def validate(plugin, persona, previous=None):
    if not isinstance(persona, dict) or set(persona) - {'prompt', 'visible_plugins', 'visible_mcp'}:
        raise ValueError('自管理人格仅支持 prompt、visible_plugins、visible_mcp')
    previous = previous or {}
    sources = plugin.runtime.mcp.sources()
    plugins = {row['name'] for row in plugin.runtime.registry.installed_catalog()}
    selected = persona.get('visible_plugins')
    if selected is not None:
        if not isinstance(selected, list) or any(not isinstance(item, str) for item in selected):
            raise ValueError('visible_plugins 须为插件 ID 数组或 null；MCP 服务器请填写 visible_mcp')
        selected = optional_ids(selected)
        misplaced = [item for item in selected if (item in sources and item not in plugins) or item.startswith('mcp.')]
        if misplaced:
            raise ValueError('MCP 服务器 ID 请放入 visible_mcp，不要放入 visible_plugins：' + ', '.join(misplaced))
        unknown = set(selected) - plugins - set(previous.get('visible_plugins') or [])
        if unknown:
            raise ValueError('未知插件 ID：' + ', '.join(sorted(unknown)) + '；先用 team_get_member 查看 available_plugins，MCP 使用 visible_mcp')
    result = managed_persona(persona.get('prompt'), selected, persona.get('visible_mcp'))
    selected_mcp = result['visible_mcp']
    if selected_mcp is not None:
        unknown = set(selected_mcp) - sources.keys() - set(previous.get('visible_mcp') or [])
        if unknown:
            raise ValueError('未知 MCP 服务器 ID：' + ', '.join(sorted(unknown)) + '；先用 team_get_member 查看 available_mcp')
    return result


def options(plugin, agent_id):
    return {
        'available_plugins': [
            {'id': row['name'], 'name': row['label'], 'required': row['required'], 'available': row['available']}
            for row in plugin.runtime.registry.installed_catalog()
        ],
        'available_mcp': plugin.runtime.mcp.visibility_catalog(agent_id),
    }
