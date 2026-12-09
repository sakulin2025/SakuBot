"""Native skill functions use plugin authorization, never model tool loading."""
from dataclasses import dataclass
import re
import jsonschema


@dataclass(frozen=True)
class SkillFunction:
    owner: str
    skill: str
    name: str
    description: str
    parameters: dict
    handler: object
    audience: str = 'all'


def enabled(runtime, invocation):
    instance = invocation.instance
    if instance:
        instance.ensure_active()
        if not instance.tools_enabled:
            return False
        if instance.fork_source and not runtime.agents.get(instance.fork_source).tools_enabled:
            return False
    return True


def register(service, owner, skill, name, description, parameters, handler, *, audience='all'):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', skill) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
        raise ValueError('技能或函数名称无效')
    if audience not in ('all', 'main') or not callable(handler):
        raise ValueError('技能函数使用范围或处理器无效')
    jsonschema.Draft202012Validator.check_schema(parameters)
    identifier = owner + '.' + skill
    key = (identifier, name)
    if key in service.functions:
        raise ValueError('技能函数重复：' + identifier + ':' + name)
    service.functions[key] = SkillFunction(owner, identifier, name, description, parameters, handler, audience)


def allowed(service, function, invocation, *, execute=False):
    if service.functions.get((function.skill, function.name)) is not function:
        return False
    if function.skill not in service.declarations or function.skill in service._removed:
        return False
    if not service.runtime.registry.loaded(function.owner):
        return False
    if not service.runtime.registry.availability(function.owner)['available']:
        return False
    if invocation is None:
        return service.runtime.tool_access.allowed(invocation, function.audience, execute=execute)
    if not enabled(service.runtime, invocation):
        return False
    if function.owner not in service.runtime.registry.visible_plugin_ids(invocation):
        return False
    return service.runtime.tool_access.allowed(invocation, function.audience, execute=execute)
