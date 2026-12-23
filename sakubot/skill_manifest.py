"""Skill function declarations, independent of model tool schemas."""
import re
import jsonschema
from .workspace import safe_path

NAME = re.compile(r'[A-Za-z0-9_-]{1,64}')


def declarations(data, directory):
    functions = data.get('functions', {})
    if data.get('scripts'):
        raise ValueError('旧 scripts 声明请迁移为 functions；技能函数不再通过工具转发')
    if not isinstance(functions, dict) or len(functions) > 100:
        raise ValueError('functions 必须为最多 100 个具名函数的映射')
    result = {}
    for name, spec in functions.items():
        if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(spec, dict):
            raise ValueError('技能函数声明无效')
        backend, path = spec.get('backend', ''), spec.get('path', '')
        if bool(backend) == bool(path):
            raise ValueError('技能函数须选择 backend 或脚本 path 之一')
        if backend and (not isinstance(backend, str) or not NAME.fullmatch(backend)):
            raise ValueError('技能 backend 名称无效')
        callable_name = spec.get('callable', name)
        if path:
            if not isinstance(path, str) or not path.startswith('scripts/') or not path.endswith('.py'):
                raise ValueError('技能脚本须为 scripts/ 下的 Python 文件')
            file = safe_path(directory, path, allow_root=False)
            if not file.is_file() or file.stat().st_size > 256 * 1024:
                raise ValueError('技能脚本不存在或超过 256 KiB')
            if not isinstance(callable_name, str) or not callable_name.isidentifier():
                raise ValueError('技能脚本 callable 无效')
        parameters = spec.get('parameters')
        if parameters is not None:
            if not isinstance(parameters, dict) or parameters.get('type') != 'object':
                raise ValueError('技能参数 Schema 根节点必须为 object')
            try:
                jsonschema.Draft202012Validator.check_schema(parameters)
            except jsonschema.SchemaError as exc:
                raise ValueError('技能参数 Schema 无效') from exc
        timeout = spec.get('timeout', 120)
        if type(timeout) is not int or not 1 <= timeout <= 600:
            raise ValueError('技能 timeout 范围为 1～600 秒')
        description = spec.get('description', '')
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError('技能函数描述无效')
        label = spec.get('label', '')
        if not isinstance(label, str) or len(label) > 160:
            raise ValueError('技能函数 label 须为最多 160 字符的文本')
        requires = spec.get('requires', [])
        if not isinstance(requires, list) or any(not isinstance(item, str) or not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+:[A-Za-z0-9_-]{1,64}', item) for item in requires):
            raise ValueError('requires 须为明确的 技能ID:后端函数名 列表')
        result[name] = {'backend': backend, 'path': path, 'callable': callable_name,
                        'parameters': parameters, 'description': description, 'timeout': timeout,
                        'requires': sorted(set(requires))}
        if label:
            result[name]['label'] = label
    return result


def keywords(data):
    values = data.get('keywords', [])
    if not isinstance(values, list) or len(values) > 100 or any(not isinstance(x, str) or len(x) > 100 for x in values):
        raise ValueError('keywords 必须为短字符串列表')
    return values
