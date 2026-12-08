"""Server configuration owned by the framework MCP client."""
import copy
import json
import math
import re
import uuid
from urllib.parse import urlsplit

DEFAULTS = {'id': '', 'name': '', 'enabled': False, 'transport': 'streamable-http',
            'url': '', 'command': '', 'args_json': '[]', 'cwd': '', 'env_json': '{}',
            'headers_json': '{}', 'allowed_agents': '*', 'tools': '*', 'excluded_tools': [],
            'connect_timeout': 30, 'call_timeout': 120, 'refresh_interval': 60}
SECRETS = ('env_json', 'headers_json')


def names(value):
    return set(part.strip() for part in re.split(r'[\r\n,]+', value) if part.strip())


def parse_json(value, label, kind):
    try:
        result = json.loads(value)
    except (ValueError, TypeError):
        raise ValueError(label + '必须是有效 JSON') from None
    if not isinstance(result, kind):
        raise ValueError(label + ('必须为 JSON 对象' if kind is dict else '必须为 JSON 数组'))
    if kind is list and any(not isinstance(v, str) or '\x00' in v for v in result):
        raise ValueError(label + '只能包含字符串')
    if kind is dict and any(not isinstance(k, str) or not isinstance(v, str)
                            or '\x00' in k + v for k, v in result.items()):
        raise ValueError(label + '只能包含字符串键值')
    return result


def validate(value, previous=None):
    if not isinstance(value, dict):
        raise ValueError('服务器配置必须是对象')
    row = {**copy.deepcopy(DEFAULTS), **(previous or {})}
    for key in DEFAULTS:
        if key in value and (key not in SECRETS or value[key] != ''):
            row[key] = value[key]
    row['id'] = (previous or {}).get('id') or row['id'] or uuid.uuid4().hex[:12]
    if not isinstance(row['id'], str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,40}', row['id']):
        raise ValueError('服务器 ID 仅支持 1～40 位字母、数字、下划线和短横线')
    for key in ('name', 'url', 'command', 'cwd', 'allowed_agents', 'tools'):
        if not isinstance(row[key], str) or '\x00' in row[key]:
            raise ValueError('服务器配置字段无效')
        row[key] = row[key].strip()
    if not row['name'] or len(row['name']) > 100 or type(row['enabled']) is not bool:
        raise ValueError('请填写服务器名称和启用状态')
    if row['transport'] not in ('stdio', 'streamable-http', 'sse'):
        raise ValueError('传输方式无效')
    if row['transport'] in ('streamable-http', 'sse'):
        try:
            url = urlsplit(row['url'])
            valid = url.scheme in ('http', 'https') and url.hostname and not (url.username or url.password or url.fragment)
            url.port
        except ValueError:
            valid = False
        if not valid or any(c.isspace() for c in row['url']):
            raise ValueError('请填写完整 HTTP/HTTPS 地址；凭据请使用请求头')
    elif not row['command'] or any(c in row['command'] for c in '\r\n'):
        raise ValueError('请填写可执行命令，参数单独填写')
    parse_json(row['args_json'], '参数', list)
    parse_json(row['env_json'], '环境变量', dict)
    headers = parse_json(row['headers_json'], '请求头', dict)
    for key, val in headers.items():
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key) or any(c in val for c in '\r\n'):
            raise ValueError('请求头格式无效')
    for key in ('connect_timeout', 'call_timeout', 'refresh_interval'):
        val = row[key]
        if isinstance(val, bool) or not isinstance(val, (float, int)) or not math.isfinite(val) or not 1 <= val <= 86400:
            raise ValueError('超时与刷新间隔须为 1～86400 秒')
    if any(v != '*' and not re.fullmatch(r'[A-Za-z0-9_:.-]+', v) for v in names(row['allowed_agents'])):
        raise ValueError('允许的 Agent ID 无效')
    if not isinstance(row['excluded_tools'], list) or any(not isinstance(v, str) for v in row['excluded_tools']):
        raise ValueError('工具选择无效')
    return row


def public(row):
    result = copy.deepcopy(row)
    for key in SECRETS:
        result[key] = ''
        result[key + '_configured'] = row[key] not in ('', '{}')
    return result
