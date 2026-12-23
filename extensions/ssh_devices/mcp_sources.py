"""SSH-owned persisted MCP declarations and their management entry points."""
import asyncio
import copy
import hashlib
import json
import math
import re
import uuid
from urllib.parse import urlsplit

import httpx2

from sakubot.plugin_support import field, collection
from .client import PluginError, read_json, write_json
from .mcp_transport import Pool, transport

DEFAULTS = {'id': '', 'name': '', 'device_id': '', 'mode': 'stdio', 'enabled': False,
            'command': '', 'args_json': '[]', 'cwd': '', 'env_json': '{}', 'url': '',
            'headers_json': '{}', 'platform': 'auto', 'allowed_agents': '*', 'tools': '*',
            'connect_timeout': 30, 'call_timeout': 120, 'refresh_interval': 60, 'revision': ''}
FIELDS = [field('name', '名称', required=True), field('device_id', '设备', 'select', options_from='devices', required=True),
          field('mode', '访问方式', 'select', default='stdio', options=[{'value': 'stdio', 'label': '远端 stdio'}, {'value': 'streamable-http', 'label': 'SSH 隧道 Streamable HTTP'}]),
          field('enabled', '启用连接', 'boolean', default=False), field('command', '远端可执行命令'),
          field('args_json', '命令参数 · JSON 数组', 'text', default='[]'), field('cwd', '远端工作目录'),
          field('env_json', '环境变量 · JSON', 'secret', placeholder='留空保留，{} 清空'), field('url', '远端 MCP URL', placeholder='http://127.0.0.1:8765/mcp'),
          field('headers_json', '请求头 · JSON', 'secret', placeholder='留空保留，{} 清空'),
          field('platform', '远端系统 · stdio', 'select', default='auto', options=[{'value': 'auto', 'label': '自动识别'}, {'value': 'posix', 'label': 'Linux / macOS'}, {'value': 'windows', 'label': 'Windows'}]),
          field('allowed_agents', '允许的 Agent · 每行一个 ID，* 为全部', 'text', default='*'),
          field('tools', '允许的工具 · 每行一个原始名称，* 为全部', 'text', default='*'),
          field('connect_timeout', '连接超时 · 秒', 'number', default=30, min=1, max=86400),
          field('call_timeout', '调用超时 · 秒', 'number', default=120, min=1, max=86400),
          field('refresh_interval', '工具刷新间隔 · 秒', 'number', default=60, min=1, max=86400)]
SECTION = collection('mcp', 'MCP', FIELDS, columns=[field('name', '名称'), field('device', '设备'), field('mode', '方式'),
    field('enabled', '启用', 'boolean'), field('status', '状态'), field('tool_count', '工具数'), field('progress', '进度'), field('error', '错误')], row_commands=[{'id': 'connect', 'label': '连接'},
    {'id': 'disconnect', 'label': '断开'}, {'id': 'reconnect', 'label': '重新连接'}])


class MCPSources:
    def __init__(self, plugin):
        self.plugin = plugin
        self.client = plugin.client
        self.path = plugin.data_dir / 'mcp.json'
        self.pool = Pool(self.client)
        self.lock = asyncio.Lock()
        self.suspended = set()
        data = read_json(self.path, {'sources': []})
        if not isinstance(data, dict) or not isinstance(data.get('sources'), list):
            raise PluginError('SSH MCP 数据文件格式无效，不会清空已有记录。')
        self.rows = [self.validate(row, loaded=True) for row in data['sources']]
        if len({row['id'] for row in self.rows}) != len(self.rows):
            raise PluginError('SSH MCP 声明 ID 重复。')
        self.publish()

    def validate(self, values, previous=None, *, loaded=False):
        def fail(key, expected, value):
            raise PluginError(f'{"details." + key if key else "details"}：应为{expected}，实际为 {type(value).__name__}')

        if not isinstance(values, dict):
            fail('', '配置对象', values)
        unknown = set(values) - DEFAULTS.keys()
        if unknown:
            raise PluginError('未知 MCP 配置字段：' + ', '.join('details.' + str(key) for key in sorted(unknown, key=str)))
        row = {**copy.deepcopy(DEFAULTS), **(previous or {})}
        for key, value in values.items():
            if key not in ('env_json', 'headers_json') or value != '':
                row[key] = value
        row['id'] = (previous or {}).get('id') or row['id'] or uuid.uuid4().hex[:12]
        for key in ('allowed_agents', 'tools'):
            value = row[key]
            if isinstance(value, list):
                for index, item in enumerate(value):
                    if not isinstance(item, str):
                        fail(f'{key}[{index}]', '字符串', item)
                row[key] = '\n'.join(value)
            elif not isinstance(value, str):
                fail(key, '逐行字符串或字符串数组，* 表示全部', value)
        for key in ('id', 'name', 'device_id', 'command', 'cwd', 'url', 'allowed_agents', 'tools', 'revision'):
            value = row[key]
            if not isinstance(value, str) or '\x00' in value:
                fail(key, '不含 NUL 的字符串', value)
            row[key] = value.strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', row['id']):
            fail('id', '1～40 位字母、数字、下划线或连字符', row['id'])
        for key in ('name', 'device_id'):
            if not row[key]:
                fail(key, '非空字符串', row[key])
        if type(row['enabled']) is not bool:
            fail('enabled', '布尔值 true/false', row['enabled'])
        if not loaded:
            row['device_id'] = self.client.device(row['device_id'])['id']
        for key, choices in [('mode', ('stdio', 'streamable-http')), ('platform', ('auto', 'posix', 'windows'))]:
            if row[key] not in choices:
                fail(key, '/'.join(choices), row[key])
        for key, kind in [('args_json', list), ('env_json', dict), ('headers_json', dict)]:
            if not isinstance(row[key], str):
                fail(key, 'JSON 数组字符串' if kind is list else 'JSON 对象字符串', row[key])
            try:
                parsed = json.loads(row[key])
            except ValueError:
                raise PluginError('details.' + key + '：应为有效的 JSON 字符串') from None
            if not isinstance(parsed, kind):
                fail(key, 'JSON 字符串数组' if kind is list else 'JSON 字符串键值对象', parsed)
            for index, item in (enumerate(parsed) if kind is list else parsed.items()):
                if not isinstance(item, str) or '\x00' in item or (kind is dict and '\x00' in index):
                    fail(f'{key}[{index}]', '不含 NUL 的字符串', item)
        env, headers = json.loads(row['env_json']), json.loads(row['headers_json'])
        if any(not key or '=' in key for key in env):
            raise PluginError('details.env_json：环境变量名称不能为空或包含 =')
        if any(not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key) or '\r' in value or '\n' in value for key, value in headers.items()):
            raise PluginError('details.headers_json：请求头名称无效或值包含换行')
        if row['mode'] == 'stdio':
            if not row['command'] or any(c in row['command'] for c in '\r\n'):
                fail('command', '非空可执行命令，参数放入 args_json', row['command'])
        else:
            try:
                url = urlsplit(row['url'])
                valid = url.scheme in ('http', 'https') and url.hostname and not (url.username or url.password or url.fragment)
                valid = valid and (url.port is None or 1 <= url.port <= 65535)
                normalized = httpx2.URL(row['url'])
                valid = valid and normalized.host and not normalized.userinfo
            except (ValueError, httpx2.InvalidURL):
                valid = False
            if not valid or '\\' in row['url'] or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in row['url']):
                fail('url', '完整 HTTP(S) 地址，凭据放入 headers_json', row['url'])
        for key in ('connect_timeout', 'call_timeout', 'refresh_interval'):
            value = row[key]
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 1 <= value <= 86400:
                fail(key, '1～86400 的有限数值（秒）', value)
        allowed = [name.strip() for name in re.split(r'[\r\n,]+', row['allowed_agents']) if name.strip()]
        if any(name != '*' and not re.fullmatch(r'[A-Za-z0-9_:.-]+', name) for name in allowed):
            raise PluginError('details.allowed_agents：应为 Agent ID 字符串或数组，* 表示全部')
        if not row['revision']:
            row['revision'] = uuid.uuid4().hex
        return row

    def save(self):
        write_json(self.path, {'sources': self.rows})

    def publish(self):
        entries = []
        for row in self.rows:
            device = self.client.devices.get(row['device_id'])
            if not device or row['device_id'] in self.suspended:
                continue
            snapshot = copy.deepcopy(row)
            version = hashlib.sha256(json.dumps([row['revision'], device['address'], device['port'], device['username']], sort_keys=True).encode()).hexdigest()
            entries.append({key: row[key] for key in ('id', 'name', 'enabled', 'allowed_agents', 'tools', 'connect_timeout', 'call_timeout', 'refresh_interval')})
            entries[-1].update(revision=version, transport_label='SSH · ' + row['mode'], management_tool='ssh_mcp',
                               open_transport=lambda *, diagnostics=None, record=snapshot: transport(self.pool, record, diagnostics=diagnostics))
        self.plugin.manage_mcp_sources(entries)

    def find(self, reference):
        if isinstance(reference, str) and reference.startswith(self.plugin.id + ':'):
            reference = reference.split(':', 1)[1]
        return self.client.find({row['id']: row for row in self.rows}, reference, 'MCP 连接', 'name')

    def view(self):
        rows = []
        framework = {row['id']: row for row in self.plugin.runtime.mcp.state()['data']['servers']}
        for source in self.rows:
            row = copy.deepcopy(source)
            for key in ('env_json', 'headers_json'):
                row[key] = ''
                row[key + '_configured'] = source[key] not in ('', '{}')
            row['source_id'] = self.plugin.id + ':' + source['id']
            row['device'] = self.client.devices.get(source['device_id'], {}).get('name', '设备不存在')
            row['status'] = framework.get(row['source_id'], {}).get('status', '设备不存在' if source['device_id'] not in self.client.devices else '未就绪')
            state = framework.get(row['source_id'], {})
            for key in ('error', 'tool_count', 'ready', 'phase', 'phase_started_at', 'started_at', 'deadline_at',
                        'elapsed_seconds', 'next_retry_at', 'progress', 'timed_out', 'exit_code', 'stderr_tail', 'hint'):
                row[key] = state.get(key, '' if key in ('error', 'progress', 'stderr_tail', 'hint', 'phase') else None)
            rows.append(row)
        return rows

    async def action(self, action='list', source_id='', device='', details=None):
        async with self.lock:
            if action == 'list':
                device_id = self.client.device(device)['id'] if device else ''
                return {'sources': [row for row in self.view() if not device_id or row['device_id'] == device_id]}
            previous = None if action == 'add' else self.find(source_id)
            if action == 'get':
                return next(row for row in self.view() if row['id'] == previous['id'])
            old = copy.deepcopy(self.rows)
            reconnect = ''
            try:
                if action in ('add', 'update'):
                    if details is not None and not isinstance(details, dict):
                        raise PluginError('details：应为配置对象，实际为 ' + type(details).__name__)
                    value = dict(details or {})
                    if device:
                        value['device_id'] = self.client.device(device)['id']
                    row = self.validate(value, previous)
                    if action == 'add' and any(item['id'] == row['id'] for item in self.rows):
                        raise ValueError('MCP ID 重复')
                    if previous and row != previous:
                        row['revision'] = uuid.uuid4().hex
                    self.rows = [row if item is previous else item for item in self.rows] if previous else [*self.rows, row]
                elif action == 'remove':
                    row = previous
                    self.rows = [item for item in self.rows if item is not previous]
                elif action in ('connect', 'disconnect', 'reconnect'):
                    row = dict(previous)
                    row['enabled'] = action != 'disconnect'
                    if action == 'reconnect':
                        row['revision'] = uuid.uuid4().hex
                        reconnect = self.plugin.id + ':' + row['id']
                    self.rows = [row if item is previous else item for item in self.rows]
                else:
                    raise PluginError('action：仅支持 list/get/add/update/remove/connect/disconnect/reconnect')
                self.save()
                self.publish()
            except BaseException:
                self.rows = old
                raise
            if reconnect:
                self.plugin.runtime.mcp.retire(reconnect)
            if action == 'remove':
                return {'removed': row['id'], 'source_id': self.plugin.id + ':' + row['id']}
            return next(item for item in self.view() if item['id'] == row['id'])

    async def device_action(self, action, device='', details=None):
        if action not in ('add', 'update', 'remove'):
            return await self.client.device_action(action, device, details)
        async with self.lock:
            device_id = self.client.device(device)['id'] if action != 'add' else ''
            suspended = bool(device_id and (action == 'remove' or any(
                key in (details or {}) and (details or {})[key] != self.client.devices[device_id][key]
                for key in ('address', 'port', 'username'))))
            if suspended:
                self.suspended.add(device_id)
            try:
                if suspended:
                    self.plugin.publish_workspaces()
                    self.publish()
                    await self.plugin.runtime.workspaces.wait_owner_closed(self.plugin.id)
                    await self.plugin.runtime.mcp.wait_owner_closed(self.plugin.id)
                result = await self.client.device_action(action, device, details)
                remaining = [row for row in self.rows if row['device_id'] != device_id] if action == 'remove' else self.rows
                if len(remaining) != len(self.rows):
                    self.rows = remaining
                    self.save()
                return result
            finally:
                self.suspended.discard(device_id)
                if self.plugin.runtime.registry.loaded(self.plugin.id):
                    self.plugin.publish_workspaces()
                    self.publish()

    async def close(self):
        await self.pool.close()
