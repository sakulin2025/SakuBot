"""Owned declarations; opaque plugin configuration stays with the plugin."""
import copy
import hashlib
import json
import inspect
import re
from dataclasses import dataclass

from .configuration import DEFAULTS, names


@dataclass(eq=False)
class Source:
    row: dict
    signature: str
    owner: object = None
    open_transport: object = None
    management_tool: str = ''
    transport_diagnostics: bool = False

    @property
    def id(self):
        return self.row['id']

    @property
    def owner_id(self):
        return self.owner.id if self.owner else 'mcp'

    @property
    def group(self):
        return 'mcp_' + hashlib.sha256(self.id.encode()).hexdigest()[:40]


def manual_source(row):
    transport = {key: value for key, value in row.items() if key not in ('name', 'enabled', 'allowed_agents', 'tools', 'excluded_tools')}
    return Source(copy.deepcopy(row), json.dumps(transport, sort_keys=True, ensure_ascii=False))


def plugin_source(owner, entry):
    if not isinstance(entry, dict):
        raise ValueError('MCP 声明必须为对象')
    local_id = entry.get('id')
    if not isinstance(local_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', local_id):
        raise ValueError('MCP 声明 ID 无效')
    name, revision = entry.get('name'), entry.get('revision')
    if not isinstance(name, str) or not name.strip() or not isinstance(revision, str) or not revision:
        raise ValueError('MCP 声明需要名称和稳定的配置版本')
    opener = entry.get('open_transport')
    if not callable(opener):
        raise ValueError('MCP 声明需要 open_transport 工厂')
    try:
        inspect.signature(opener).bind(diagnostics=None)
        transport_diagnostics = True
    except (TypeError, ValueError):
        transport_diagnostics = False
    row = {key: copy.deepcopy(entry.get(key, DEFAULTS[key])) for key in
           ('enabled', 'allowed_agents', 'tools', 'connect_timeout', 'call_timeout', 'refresh_interval')}
    if type(row['enabled']) is not bool:
        raise ValueError('MCP 启用状态无效')
    for key in ('allowed_agents', 'tools'):
        if not isinstance(row[key], str):
            raise ValueError('MCP 范围须为逐行字符串')
    if any(item != '*' and not re.fullmatch(r'[A-Za-z0-9_:.-]+', item) for item in names(row['allowed_agents'])):
        raise ValueError('MCP Agent 范围无效')
    for key in ('connect_timeout', 'call_timeout', 'refresh_interval'):
        value = row[key]
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not 1 <= value <= 86400:
            raise ValueError('MCP 超时与刷新间隔须为 1～86400 秒')
    label = entry.get('transport_label', '插件连接')
    tool = entry.get('management_tool', '')
    if not isinstance(label, str) or not isinstance(tool, str):
        raise ValueError('MCP 声明元数据无效')
    row.update(id=owner.id + ':' + local_id, name=name.strip(), transport=label,
               excluded_tools=[], local_id=local_id)
    signature = json.dumps([revision, row, tool], sort_keys=True, ensure_ascii=False)
    return Source(row, signature, owner, opener, tool, transport_diagnostics)
