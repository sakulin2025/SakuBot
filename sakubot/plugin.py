import asyncio
import importlib
import importlib.util
import json
import re
from .components import PLUGIN_ID, plugin_conflict
import time
import uuid
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path

from starlette.routing import compile_path

import jsonschema
from .tool_display import ToolDisplay
from .store import encode
from .components import BUILTIN_ROOT, RETIRED, required, builtin, canonical, system_ids
from .injections import injection
from .plugin_build import load_sources
from .plugin_icons import icon_style, icon_url as plugin_icon_url, icon_version as plugin_icon_version, resolve_icon_file

_ACTIVE_TOOL_CALL = ContextVar('active_tool_call', default=None)

PAGE_GROUPS = {
    'system': ('系统功能', 30),
    'conversation': ('会话连接', 40),
    'smart_home': ('智能家居', 50),
    'network': ('网络与设备', 60),
    'media': ('媒体娱乐', 70),
    'productivity': ('效率工具', 80),
    'extensions': ('插件', 100),
}

@dataclass
class Invocation:
    run_id: str
    target: str
    actor: str = ""
    task_id: str = ""
    call_id: str = ""
    persona_id: str = ""
    agent_id: str = "main"
    model_id: str = ""
    instance: object = None
    control: object = None
    origin: str = "agent"
    metadata: dict = field(default_factory=dict)
    temporary_context: list = field(default_factory=list)
    temporary_next: list = field(default_factory=list)
    send_result_to_source: bool = True
    temporary_tools: dict = field(default_factory=dict)
    workspace_selection: tuple | None = field(default=None, init=False, repr=False)
    _model_tools: dict | None = field(default=None, init=False, repr=False)
    _tool_group_loads: dict = field(default_factory=dict, init=False, repr=False)

    def inject_temporary(self, content, *, source='plugin', category='reminder', priority=0):
        """Supply a reminder to the next model request of this invocation only."""
        if content:
            self.temporary_next.append(injection(content, source=source, category=category, lifetime='request', priority=priority))

    def inject_context(self, content, *, source='plugin', category='guidance', lifetime='wake', role='system', priority=0):
        if content:
            item = injection(content, source=source, category=category, lifetime=lifetime, role=role, priority=priority)
            (self.temporary_next if lifetime == 'request' else self.temporary_context).append(item)


def temporary_messages(content):
    if not isinstance(content, str) or len(content) > 200000:
        raise ValueError('临时上下文必须为文本，最多200000字符')
    return [{'role': 'system', 'content': content}] if content else []


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: object
    plugin_id: str = ""
    audience: str = "all"
    group: str = ""
    visible: object = None
    exposure: str = "deferred"
    display: ToolDisplay | None = None

    def schema(self):
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


class ToolResultError(RuntimeError):
    """A failed tool invocation with a structured, model-readable result."""
    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


def object_schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


def text(description=""):
    return {"type": "string", "description": description}


class Plugin:
    """Trusted local code. setup registers tools; start/stop manage event sources."""
    name = "plugin"

    def __init__(self, runtime):
        self.runtime = runtime
        self.jobs = []
        self.id = getattr(type(self), "_runtime_id", self.name)

    def system_task(self, title, *, retry=None):
        if retry is not None and not callable(retry):
            raise ValueError('重试操作必须是异步函数')
        tasks = self.runtime.system_tasks
        task = tasks.start(self.id, title)
        if retry is not None:
            tasks.retries[task.id] = (self, retry)
        return task

    def availability(self):
        return {"available": True, "reason": ""}

    def prompt_context(self, invocation):
        """Legacy compatibility hook. The runtime does not collect it."""
        return ''

    def onboarding(self):
        return []

    def delivery_adapter(self, identifier, handler, *, accepts, availability=None, timeout=30):
        return self.runtime.deliveries.declare(self.id, identifier, handler, accepts, availability or self.availability, timeout)

    @property
    def state(self):
        from .plugin_support import PluginState
        return PluginState(self)

    def artifact(self, path, name=None, *, max_bytes=None):
        from .artifacts import publish
        return publish(self, path, name)

    def preview_images(self, invocation, paths, *, note='页面预览'):
        from .artifacts import preview_images
        return preview_images(self, invocation, paths, note)

    def configure(self, defaults=None, *, secrets=()):
        from .plugin_support import PluginConfig
        self._configuration = PluginConfig(self, defaults, secrets)
        return self._configuration

    def manage_models(self, models, *, asr=None, tts=None):
        """Replace this plugin's model entries and optional speech handlers."""
        registry = self.runtime.registry
        self.runtime.config.replace_managed_models(self.id, models)
        registry.speech_handlers[self.id] = {'asr': asr, 'tts': tts}
        registry.revision = uuid.uuid4().hex

    async def synthesize_speech(self, invocation, text, *, voice_id=""):
        """Synthesize with the system's default TTS, using the caller's authorization."""
        from .tts_voices import synthesize
        return await synthesize(self.runtime, invocation, text, voice_id)

    def manage_mcp_sources(self, entries):
        """Replace this plugin's managed MCP declarations without opening transports."""
        return self.runtime.mcp.manage_sources(self, entries)

    def manage_workspaces(self, entries):
        """Replace the Shell destinations owned by this plugin."""
        self.runtime.workspaces.replace(self.id, entries)

    def manage_voices(self, entries):
        """Replace this plugin's declared voices: id, name, model_id, voice_id."""
        from .tts_voices import declare
        declare(self.runtime, self.id, entries)

    def settings_form(self, fields, *, validate=None, on_saved=None):
        self._settings_form = {'fields': fields, 'validate': validate, 'on_saved': on_saved}

    def function(self, handler, *, name=None, description=None, exposure="deferred", display=None):
        from .plugin_support import register_function
        return register_function(self, handler, name, description, exposure=exposure, display=display)

    def skill_function(self, handler, *, skill, name=None, description=None, tool_exposure=None, audience='all', display=None):
        """Register a native skill function; an optional legacy tool preserves programs."""
        from .plugin_support import describe_function
        self.skill_handler(*describe_function(handler, name, description), skill=skill,
                           tool_exposure=tool_exposure, audience=audience, display=display)
        return handler

    def skill_handler(self, name, description, parameters, handler, *, skill, tool_exposure=None, audience='all', display=None):
        parameters = parameters or object_schema()
        description = description.replace('{{plugin_id}}', self.id)
        self.runtime.skills.register_function(self.id, skill, name, description, parameters, handler, audience=audience, display=display)
        if tool_exposure is not None:
            self.tool(name, description, parameters, handler, audience=audience, exposure=tool_exposure, display=display)

    def management(self, title, sections, state, action, *, icon='plugins', order=50, group_id='extensions'):
        from .plugin_support import management
        return management(self, title, sections, state, action, icon=icon, order=order, group_id=group_id)

    def setup(self):
        pass

    async def start(self):
        pass

    async def stop(self):
        for job in self.jobs:
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)

    def background(self, coroutine):
        task = asyncio.ensure_future(coroutine)
        self.jobs.append(task)
        def finished(job):
            if job in self.jobs:
                self.jobs.remove(job)
            if not job.cancelled() and job.exception() is not None:
                self.runtime.store.log('error', self.id, 'plugin.background.failed',
                    data={'error': type(job.exception()).__name__})
        task.add_done_callback(finished)
        return task

    @property
    def calendars(self):
        return self.runtime.calendar

    @property
    def states(self):
        from .states import StateHandle
        return StateHandle(self)

    def calendar_provider(self, identifier, name, generate, *, parameters=None, categories=()):
        return self.calendars.provider(self.id, identifier, name, generate, parameters, categories)

    def event_source(self, local):
        """Fully qualified event or conversation source for this installation."""
        return self.id + '.' + local

    def resource_id(self, local):
        """Fully qualified endpoint, MCP or workspace identifier."""
        return self.id + ':' + local

    def hook_path(self, local):
        return '/hooks/' + self.id + '/' + local.lstrip('/')

    def trigger_source(self, identifier, name, parameters=None, event_schema=None, *, id_description="", subscribe=None, options=None, match=None, validate=None, legacy_ids=()):
        return self.runtime.scripts.sources.declare(self.id, identifier, name, parameters, event_schema,
            id_description=id_description.replace('{{plugin_id}}', self.id), subscribe=subscribe, options=options, match=match, validate=validate, legacy_ids=legacy_ids)

    async def emit_trigger(self, identifier, payload, *, uid=None, retry_on_full=False):
        return await self.runtime.scripts.sources.emit(
            self.id, identifier, payload, uid=uid, retry_on_full=retry_on_full)

    def publish_trigger(self, identifier, payload, *, uid=None):
        return self.runtime.scripts.spawn(self.emit_trigger(identifier, payload, uid=uid))

    def event_status(self, uid):
        return self.runtime.store.one('SELECT id,uid,kind,status,target,error FROM events WHERE uid=?', (uid,))

    def cancel_wake(self, identifier):
        return self.runtime.cancel_wake(identifier)

    async def emit(self, kind, content, **kwargs):
        return await self.runtime.emit(kind, self.name, content, **kwargs)

    async def virtual_wake(self, goal, *, agent='main', temporary_context='', wake_details=None, message_tail=None, timeout=600, visible=False, metadata=None):
        """唤醒目标 Agent（默认主 Agent）的一次性临时副本：上下文快照与权限和原身一致，
        运行结束即销毁，结果不自动投递到会话。返回与 handle.wake 相同的运行结果。"""
        handle = self.runtime.agents.fork(agent, self.id, visible=visible)
        identifier = handle.id
        try:
            return await handle.wake(goal, temporary_context=temporary_context, wake_details=wake_details,
                                     message_tail=message_tail, timeout=timeout, metadata=metadata)
        finally:
            self.runtime.agents.remove_fork(identifier)

    def conversation_source(self, identifier, name, *, handlers=None, availability=None, timeout=30, fallback=False):
        return self.runtime.conversation.declare(self.id, identifier, name, handlers or {}, availability, timeout, fallback=fallback)

    def remove_conversation_source(self, identifier):
        self.runtime.conversation.remove(self.id, identifier)

    async def receive_main(self, identifier, content, *, temporary=False, **kwargs):
        return await self.runtime.conversation.receive(self.id, identifier, content, temporary=temporary, **kwargs)

    async def respond_main(self, parts, *, invocation=None, response_id=None, send_to_source=None):
        if invocation and invocation.origin != 'script':
            self.runtime.tool_access.require_main(invocation)
        return await self.runtime.conversation.respond(parts, invocation=invocation, response_id=response_id,
                                                       send_to_source=send_to_source)

    def tool(self, name, description, parameters, handler, *, audience="all", exposure="deferred", display=None):
        if audience not in ("all", "main"):
            raise ValueError("函数使用范围无效")
        self.runtime.registry.add(Tool(name, description.replace('{{plugin_id}}', self.id), parameters or object_schema(), handler, plugin_id=self.id, audience=audience, exposure=exposure, display=display))

    def tool_matched(self, invocation, name, target):
        """Report an authorized lookup performed by a tool before executing its target."""
        self.runtime.registry.resolve_call(invocation, name, target)

    def get_agent(self, identifier):
        full_id = identifier if identifier == "main" or ":" in identifier else self.id + ":" + identifier
        return self.runtime.agents.get(full_id, self.id)

    async def reset_agent(self, identifier):
        await self.get_agent(identifier).reset()

    def clear_agent_context(self, identifier):
        self.get_agent(identifier).clear_context()

    def agent(self, identifier, name, description="", *, persona_id="", model_id="", persona_mode=""):
        return self.runtime.agents.declare(self.id, identifier, name, description, persona_id=persona_id, model_id=model_id, persona_mode=persona_mode)

    def set_agents(self, records):
        self.runtime.agents.replace(self.id, records)

    def remove_agent(self, identifier):
        self.runtime.agents.remove(self.id, identifier)

    async def run_agent(self, identifier, goal, *, invocation, context="", run_id=None):
        return await self.runtime.run_agent(self.id + ":" + identifier, goal,
            invocation=invocation, context=context, run_id=run_id)

    def page(self, identifier, title, directory, *, icon="plugins", order=50, aliases=(), group_id='extensions'):
        self.runtime.registry.add_page(self.id, identifier, title, directory, icon, order, aliases, group_id)

    def api(self, path, handler, methods=("GET",)):
        self.runtime.registry.add_api(self.id, path, handler, methods)

    def webhook(self, path, handler, methods=("POST",)):
        """Public ingress; handler must verify its own service-specific credential."""
        self.runtime.registry.add_api(self.id, path, handler, methods, webhook=True)

    def manage_apis(self, entries):
        """Replace this plugin's dynamic service endpoint declarations."""
        self.runtime.apis.catalog.declare(self.id, entries)

    @property
    def data_dir(self):
        directory = self.runtime.config.root / 'plugin_data' / self.id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    @property
    def personas(self):
        return self.runtime.personas

    @property
    def workspace(self):
        return self.runtime.workspace

    def skill(self, identifier, directory):
        return self.runtime.skills.declare(self.id, identifier, directory)

    def remove_skill(self, identifier):
        self.runtime.skills.remove(self.id, identifier)

    async def call_tool(self, name, arguments):
        invocation = Invocation("plugin:" + uuid.uuid4().hex, self.runtime.main_target(),
            agent_id='plugin:' + self.id, call_id=uuid.uuid4().hex, origin="plugin")
        with self.runtime.tool_access.handler(invocation, self.id, program=True):
            return await self.runtime.registry.call(name, arguments, invocation)


class Registry:
    def __init__(self):
        self.tools = {}
        self.tool_sources = {}
        self.speech_handlers = {}
        self.managed_voices = {}
        self.plugins = []
        self.pages = {}
        self.apis = []
        self.runtime = None
        self.inflight = {}
        self.errors = {}
        self.revision = uuid.uuid4().hex

    def loaded(self, identifier):
        return any(plugin.id == identifier for plugin in self.plugins)

    def availability(self, identifier):
        if identifier in self.tool_sources:
            return {"available": True, "state": "enabled", "reason": ""}
        plugin = next((item for item in self.plugins if item.id == identifier), None)
        if plugin is None:
            return {"available": False, "state": "unavailable" if identifier in self.errors else "disabled", "reason": self.errors.get(identifier, "")}
        try:
            from .plugin_settings import declaration, configuration, missing
            spec = declaration(self.runtime, identifier)
            if spec and missing(spec, configuration(self.runtime, identifier, spec)[0]):
                return {"available": False, "state": "pending_configuration", "reason": "请完成插件设置"}
            status = plugin.availability()
            available = bool(status.get('available', True))
            return {"available": available, "state": "enabled" if available else "unavailable", "reason": str(status.get('reason', ''))[:300]}
        except Exception:
            return {"available": False, "state": "unavailable", "reason": "插件状态获取失败"}

    def onboarding(self):
        return [dict(step, plugin_id=plugin.id, optional=True) for plugin in self.plugins for step in plugin.onboarding()]

    def add_page(self, plugin, identifier, title, directory, icon, order, aliases, group_id='extensions'):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", identifier) or any(owner == plugin for owner, _ in self.pages):
            raise ValueError("每个插件最多声明一个页面，且页面 ID 必须有效")
        if any(not alias.startswith("/") or alias.startswith("//") for alias in aliases):
            raise ValueError("插件页面别名无效")
        if group_id not in PAGE_GROUPS:
            raise ValueError('插件页面分组 ID 无效')
        if group_id == 'system' and not builtin(plugin):
            raise ValueError('系统功能分组仅限内置插件')
        group, group_order = PAGE_GROUPS[group_id]
        self.pages[(plugin, identifier)] = {"plugin_id": plugin, "id": identifier, "title": title,
            "directory": Path(directory).resolve(), "group_id": group_id, "group": group, "icon": icon, "order": order,
            "group_order": group_order, "aliases": list(aliases),
            "route": f"/extensions/{plugin}/{identifier}", "url": f"/extensions/{plugin}/{identifier}/"}

    def plugin_package_dir(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(PLUGIN_ID, identifier):
            return None
        if identifier in RETIRED or required(identifier):
            return None
        roots = (BUILTIN_ROOT,)
        if self.runtime is not None and getattr(self.runtime, 'config', None) is not None:
            roots = (BUILTIN_ROOT, self.runtime.config.root / "plugins")
        for root in roots:
            candidate = root / identifier
            if candidate.is_symlink():
                return None
            if candidate.is_dir() and (candidate / "__init__.py").is_file():
                return candidate
        return None

    def _plugin_icon(self, identifier):
        package = self.plugin_package_dir(identifier)
        if package is None:
            return {}, None
        manifest = package / "plugin.json"
        try:
            metadata = json.loads(manifest.read_text(encoding='utf-8-sig')) if manifest.is_file() and not manifest.is_symlink() else {}
        except (OSError, ValueError, UnicodeError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return metadata, resolve_icon_file(package, metadata)

    def plugin_icon_resource(self, identifier, version=''):
        _, resolved = self._plugin_icon(identifier)
        if resolved is None:
            return None
        mime, content = resolved
        if version and plugin_icon_version(content) != version:
            return None
        return mime, content

    def page_icon(self, identifier, fallback):
        metadata, resolved = self._plugin_icon(identifier)
        return {'icon': metadata.get('icon') or fallback,
                'icon_url': plugin_icon_url(identifier, resolved[1]) if resolved else '',
                **icon_style(metadata, bool(resolved and resolved[0] == 'image/svg+xml'))}

    def page_manifest(self):
        return [{**{key: value for key, value in page.items() if key != "directory"},
                 **self.page_icon(page["plugin_id"], page["icon"])}
            for page in self.pages.values() if self.loaded(page["plugin_id"])]

    def add_api(self, plugin, path, handler, methods, webhook=False):
        path = "/" + path.strip("/")
        if any(row["plugin_id"] == plugin and row["path"] == path and row.get("webhook", False) == webhook and row["methods"] & set(methods) for row in self.apis):
            raise ValueError("插件 API 路径重复")
        regex, _, converters = compile_path(path)
        self.apis.append({"plugin_id": plugin, "path": path, "regex": regex,
            "converters": converters, "methods": set(methods), "handler": handler, "webhook": webhook})
        if webhook:
            self.runtime.apis.catalog.register_legacy(plugin, path, handler, methods)

    async def dispatch(self, plugin, path, request, webhook=False):
        from fastapi import HTTPException
        if webhook:
            plugin = self.runtime.store.kv_get('plugins:legacy-hooks', {}).get(plugin, plugin)
        if not self.loaded(plugin):
            raise HTTPException(404, "插件未启用")
        if webhook:
            return await self.runtime.apis.legacy(plugin, path, request)
        for api in self.apis:
            if api["plugin_id"] == plugin and api.get("webhook", False) == webhook and request.method in api["methods"]:
                match = api["regex"].fullmatch("/" + path.strip("/"))
                if match:
                    request.path_params.update({key: api["converters"][key].convert(value) for key, value in match.groupdict().items()})
                    return await api["handler"](request)
        raise HTTPException(404, "插件接口不存在")

    def add(self, tool):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name) or tool.name in self.tools:
            raise ValueError(f"工具名称无效或重复：{tool.name}")
        jsonschema.Draft202012Validator.check_schema(tool.parameters)
        if tool.exposure not in ('core', 'deferred', 'internal'):
            raise ValueError('工具展示方式无效')
        self.tools[tool.name] = tool

    def replace_tools(self, owner, entries, *, group=""):
        if not isinstance(group, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{0,64}", group):
            raise ValueError("工具分组无效")
        retained = {name: tool for name, tool in self.tools.items()
                    if tool.plugin_id != owner or tool.group != group}
        replacement = {}
        for tool in entries:
            if not isinstance(tool, Tool) or tool.plugin_id != owner or tool.group != group:
                raise ValueError("工具声明所属插件或分组无效")
            if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name)
                    or tool.name in retained or tool.name in replacement
                    or tool.audience not in ("all", "main")
                    or tool.exposure not in ('core', 'deferred', 'internal')
                    or (tool.visible is not None and not callable(tool.visible))):
                raise ValueError("工具名称或声明无效：" + tool.name)
            jsonschema.Draft202012Validator.check_schema(tool.parameters)
            current = self.tools.get(tool.name)
            replacement[tool.name] = current if current == tool else tool
        updated = {**retained, **replacement}
        if updated != self.tools:
            self.tools = updated
            self.revision = uuid.uuid4().hex

    def authorized_plugin_ids(self, inv, *, candidates=None):
        loaded = {plugin.id for plugin in self.plugins} if candidates is None else candidates
        if inv.origin in ("dashboard", "script", "plugin"):
            return loaded | self.tool_sources.keys()
        agents = self.runtime.agents
        source = agents.source_of(inv.agent_id)
        selected = agents.visible_plugins(source)
        profile = inv.metadata.get("agent_profile")
        initial = profile["_visible_plugins"] if profile else (
            selected if source == inv.agent_id else agents.visible_plugins(inv.agent_id))
        return {identifier for identifier in loaded if required(identifier)
                or ((initial is None or identifier in initial) and (selected is None or identifier in selected))} | self.tool_sources.keys()

    def visible_plugin_ids(self, inv):
        return {identifier for identifier in self.authorized_plugin_ids(inv) if self.availability(identifier)["available"]}

    def _eligible_tools(self, inv, *, online=False):
        if not self.runtime.tool_access.enabled(inv):
            return {}
        visible = self.visible_plugin_ids(inv) if online else self.authorized_plugin_ids(inv)
        tools = dict(self.tools)
        if inv.instance and inv.instance.active:
            for name, tool in inv.instance.tools.items():
                if name in tools:
                    raise ValueError("Agent 临时函数与插件函数重名：" + name)
                tools[name] = tool
        access = self.runtime.tool_access
        available = {name: tool for name, tool in tools.items()
                     if tool.plugin_id in visible and access.allowed(inv, tool.audience)}
        for name, tool in inv.temporary_tools.items():
            if name in tools:
                raise ValueError('本轮临时函数与其他函数重名：' + name)
            if (not tool.plugin_id or tool.plugin_id in visible) and access.allowed(inv, tool.audience):
                available[name] = tool
        result = {}
        for name, tool in available.items():
            with access.handler(inv, tool.plugin_id):
                if tool.visible is None or tool.visible(inv):
                    result[name] = tool
        return result

    def available(self, inv):
        return list(self._eligible_tools(inv, online=True).values())

    @staticmethod
    def _ordered_schema(value):
        if isinstance(value, dict):
            return {key: Registry._ordered_schema(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [Registry._ordered_schema(item) for item in value]
        return value

    @staticmethod
    def _unchanged_tool(current, original, presented):
        return current is original and current == presented

    def eager_tools(self, inv):
        if inv.origin == 'agent' and not self.runtime.tool_access.main_identity(inv):
            return True
        profile = inv.metadata.get('agent_profile', {})
        return profile.get('_tool_loading', getattr(inv.instance, 'tool_loading', 'deferred')) == 'eager'

    def model_tools(self, inv):
        """Pin presentation at the first request while allowing live revocation."""
        eager = self.eager_tools(inv)
        eligible = self._eligible_tools(inv, online=eager)
        leased = set() if eager else self.runtime.tool_leases.names(inv, eligible)
        def included(name, tool):
            return tool.exposure == 'core' or (tool.exposure != 'internal' and
                (eager or name in leased or name in inv.temporary_tools or (inv.instance and name in inv.instance.tools)))
        if inv._model_tools is None:
            inv._model_tools = {
                name: (tool, replace(tool, parameters=self._ordered_schema(tool.parameters)))
                for name, tool in sorted(eligible.items())
                if included(name, tool)
            }
        else:
            inv._model_tools = {
                name: (original, presented)
                for name, (original, presented) in inv._model_tools.items()
                if self._unchanged_tool(eligible.get(name), original, presented)
                and included(name, original)
            }
        return [presented for _, presented in inv._model_tools.values()]

    def extend_model_tools(self, inv, names):
        """Explicit tool discovery can add eligible declarations to this invocation."""
        self.model_tools(inv)
        eligible = self._eligible_tools(inv)
        requested = sorted(set(names))
        if any(name not in eligible or eligible[name].exposure == 'internal' for name in requested):
            raise ValueError("工具已撤销或当前 Agent 不可见")
        for name in requested:
            tool = eligible[name]
            if name not in inv._model_tools:
                inv._model_tools[name] = (tool, replace(tool, parameters=self._ordered_schema(tool.parameters)))

    def _tool_for_call(self, name, inv):
        """Resolve execution against live authorization, independently of presentation."""
        tool = self._eligible_tools(inv).get(name)
        if tool is None:
            if inv._model_tools is not None:
                inv._model_tools.pop(name, None)
            raise ValueError("工具未注册、已禁用或当前智能体无权调用")
        if tool.plugin_id:
            state = self.availability(tool.plugin_id)
            if not state["available"]:
                if state["state"] == "pending_configuration":
                    raise ValueError("函数所属插件尚未完成设置")
                raise ValueError("函数所属插件当前不可用")
        if not self.runtime.tool_access.allowed(inv, tool.audience, execute=True):
            self.runtime.tool_access.require_main(inv)
        return tool

    def resolve_skill_call(self, inv, name, record, func='', *, display=None):
        resolution = {'skill': record['id'], 'name': record['name'], 'func': func}
        self.resolve_call(inv, name, resolution, display=display)

    def publish_tool_display(self, inv, name, display, resolution=None):
        fields = {'display': display}
        if resolution is not None:
            fields['resolution'] = resolution
        self.runtime.live.publish('tool.resolved', run_id=inv.run_id, call_id=inv.call_id,
                                  agent_id=inv.agent_id, name=name, **fields)

    @contextmanager
    def skill_tool_target(self, inv, function, arguments):
        current = _ACTIVE_TOOL_CALL.get()
        if not current or current[0] is not inv or current[2].name != 'skill_tool':
            yield
            return
        token = _ACTIVE_TOOL_CALL.set((inv, current[1], function, arguments))
        try:
            yield
        finally:
            _ACTIVE_TOOL_CALL.reset(token)

    def resolve_call(self, inv, name, resolution, *, display=None):
        """Persist resolved identity and optional presentation before executing the target."""
        current = _ACTIVE_TOOL_CALL.get()
        if not current or current[0] is not inv or current[2].name != name:
            return
        _, trace_id, tool, arguments = current
        store = self.runtime.store
        row = store.one("SELECT tool_name,display,resolution FROM tool_calls WHERE id=? AND status='running'", (trace_id,))
        if not row:
            return
        recorded = json.loads(row['resolution'])
        if row['tool_name'] != name:
            if not recorded or 'target' in recorded:
                return
            resolved = {**recorded, 'target': resolution}
        elif recorded:
            return
        else:
            resolved = resolution
        presentation = json.loads(row['display'])
        if display is not None:
            presentation.update(display)
        elif tool.display:
            presentation.update(tool.display.on_match(arguments, resolution))
        updated = store.execute("""UPDATE tool_calls SET resolution=?,display=?
            WHERE id=? AND status='running' AND resolution=?""",
            (encode(resolved), encode(presentation), trace_id, row['resolution']))
        if updated.rowcount:
            self.publish_tool_display(inv, row['tool_name'], presentation, resolved)

    async def call(self, name, arguments, inv, *, rejection=None):
        store = self.runtime.store
        known = inv.temporary_tools.get(name) or (inv.instance.tools.get(name) if inv.instance else None) or self.tools.get(name)
        last = (inv.metadata.get("function_snapshots") or [{}])[-1]
        plugin = known.plugin_id if known else next((row["plugin_id"] for row in last.get("functions", []) if row["function"]["name"] == name), "")
        raw = arguments if isinstance(arguments, str) else encode(arguments)
        display = known.display.initial() if known and known.display else {}
        trace_id = store.execute("""INSERT INTO tool_calls
          (run_id,call_id,tool_name,plugin_id,origin,arguments,display,status,started)
          VALUES (?,?,?,?,?,?,?,'running',?)""", (inv.run_id, inv.call_id, name, plugin, inv.origin, raw, encode(display), time.time())).lastrowid
        store.log("info", plugin or "registry", "tool.started", run_id=inv.run_id, tool_call_id=trace_id, data={"function": name})
        task = None
        args, invalid_json = arguments, None
        if isinstance(arguments, str):
            try:
                args = json.loads(arguments)
            except ValueError as exc:
                invalid_json = exc
        self.runtime.live.publish('tool.started', run_id=inv.run_id, call_id=inv.call_id, agent_id=inv.agent_id,
                                  name=name, plugin_id=plugin, arguments=args, display=display)
        try:
            if rejection:
                raise ValueError(rejection)
            tool = self._tool_for_call(name, inv)
            if invalid_json:
                raise invalid_json
            jsonschema.validate(args, tool.parameters)
            if inv.instance:
                await inv.instance.dispatch("tool_call", {"run_id": inv.run_id, "phase": "before", "name": name, "arguments": args, "invocation": inv})
                if self._tool_for_call(name, inv) is not tool:
                    raise ValueError("工具在调用前已更新，请按当前参数重试")
                jsonschema.validate(args, tool.parameters)
            if tool.display:
                matched = tool.display.on_match(args)
                if matched:
                    display = {**display, **matched}
                    store.execute('UPDATE tool_calls SET display=? WHERE id=?', (encode(display), trace_id))
                    self.publish_tool_display(inv, name, display)
            self.runtime.conversation.process('tool.started', publish_live=False, run_id=inv.run_id, call_id=inv.call_id,
                                              agent_id=inv.agent_id, name=name, plugin_id=plugin, arguments=args, display=display)
            token = _ACTIVE_TOOL_CALL.set((inv, trace_id, tool, args))
            try:
                with self.runtime.tool_access.handler(inv, tool.plugin_id):
                    task = asyncio.create_task(tool.handler(inv, args))
            finally:
                _ACTIVE_TOOL_CALL.reset(token)
            self.inflight.setdefault(plugin, set()).add(task)
            result = await task
            output = encode(result)
            if len(output) > 1000000:
                output = encode({"truncated": True, "preview": output[:1000000]})
            store.execute("UPDATE tool_calls SET output=?,status='done',finished=? WHERE id=?", (output, time.time(), trace_id))
            store.log("info", plugin, "tool.completed", run_id=inv.run_id, tool_call_id=trace_id, data={"function": name})
            if inv.instance:
                await inv.instance.dispatch("tool_call", {"run_id": inv.run_id, "phase": "after", "name": name, "result": result, "invocation": inv})
            self.runtime.conversation.process('tool.completed', run_id=inv.run_id, call_id=inv.call_id, agent_id=inv.agent_id, name=name, output=output[:20000])
            return result
        except BaseException as exc:
            if isinstance(exc, ToolResultError):
                store.execute("UPDATE tool_calls SET output=? WHERE id=?", (encode(exc.result), trace_id))
            cancelled = isinstance(exc, asyncio.CancelledError)
            error = "操作被中断，远端结果可能未知" if cancelled else (str(exc)[:500] if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__)
            store.execute("UPDATE tool_calls SET status=?,finished=?,error=? WHERE id=?",
                ("interrupted" if cancelled else "failed", time.time(), error, trace_id))
            store.log("warning" if cancelled else "error", plugin or "registry", "tool.interrupted" if cancelled else "tool.failed",
                run_id=inv.run_id, tool_call_id=trace_id, data={"function": name, "error": error})
            if inv.instance:
                await inv.instance.dispatch("tool_call", {"run_id": inv.run_id, "phase": "error", "name": name, "error": error, "invocation": inv})
            self.runtime.conversation.process('tool.failed', run_id=inv.run_id, call_id=inv.call_id, agent_id=inv.agent_id, name=name, error=error)
            if cancelled and not asyncio.current_task().cancelling():
                raise RuntimeError("插件已停用，操作结果可能未知") from None
            raise
        finally:
            if task:
                self.inflight.get(plugin, set()).discard(task)

    async def load(self, runtime):
        self.runtime = runtime
        for name in [*system_ids(), *runtime.config.settings.plugins]:
            try:
                await self.enable(name)
            except Exception as exc:
                self.errors[name] = '加载失败（' + type(exc).__name__ + '）'
                runtime.store.log('error', name, 'plugin.failed', data={'error': type(exc).__name__})
                if required(name):
                    raise RuntimeError('系统基础能力加载失败：' + name) from exc

    def remove_entries(self, identifier, *, preserve_leases=False):
        if hasattr(self.runtime, 'system_tasks'):
            self.runtime.system_tasks.interrupt_owner(identifier)
        self.runtime.apis.catalog.remove_owner(identifier)
        self.runtime.workspaces.remove_owner(identifier)
        if hasattr(self.runtime, "mcp"):
            self.runtime.mcp.remove_owner(identifier)
        if identifier in self.runtime.config.managed_owners.values():
            self.runtime.config.replace_managed_models(identifier, [])
        self.speech_handlers.pop(identifier, None)
        self.managed_voices = {k:v for k,v in self.managed_voices.items() if v["managed_by"] != identifier}
        self.runtime.scripts.sources.remove_owner(identifier)
        self.runtime.deliveries.remove_owner(identifier)
        self.runtime.conversation.remove_owner(identifier)
        self.runtime.skills.remove_owner(identifier)
        self.runtime.calendar.remove_owner(identifier)
        self.runtime.states.remove_owner(identifier)
        self.runtime.agents.remove(identifier, preserve_leases=preserve_leases)
        self.tools = {name: tool for name, tool in self.tools.items() if tool.plugin_id != identifier}
        self.pages = {key: page for key, page in self.pages.items() if page["plugin_id"] != identifier}
        self.apis = [api for api in self.apis if api["plugin_id"] != identifier]
        self.revision = uuid.uuid4().hex

    async def enable(self, name, start=False):
        name = canonical(name)
        if name in RETIRED:
            raise ValueError("插件功能已移除")
        if name in self.tool_sources:
            raise ValueError("名称已由框架工具来源使用")
        if self.loaded(name):
            return
        if not re.fullmatch(PLUGIN_ID, name):
            raise ValueError("插件名称无效")
        if not builtin(name) and plugin_conflict(self.runtime.config.root, name, exclude=name):
            raise ValueError('同名插件已存在')
        if required(name):
            module = importlib.import_module("sakubot.system." + name)
        elif (BUILTIN_ROOT / name / "__init__.py").is_file():
            module = importlib.import_module("sakubot.plugins." + name)
        else:
            from .plugin_dependencies import activate
            activate(self.runtime.config.root)
            prefix = 'sakubot_extension_' + name
            for key in list(sys.modules):
                if key == prefix or key.startswith(prefix + '.'):
                    del sys.modules[key]
            importlib.invalidate_caches()
            package = self.runtime.config.root / "plugins" / name
            path = package / "__init__.py" if package.is_dir() else self.runtime.config.root / "plugins" / (name + ".py")
            spec = importlib.util.spec_from_file_location("sakubot_extension_" + name, path,
                submodule_search_locations=[str(package)] if package.is_dir() else None)
            if not spec or not spec.loader:
                raise ValueError("无法加载插件")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
        if '@' in name:
            # Keep historical installations bound to their original data directory.
            module.Extension._runtime_id = name
        plugin = module.Extension(self.runtime)
        plugin.id = name
        try:
            plugin.setup()
            if hasattr(module, '__path__'):
                self.runtime.skills.discover(name, Path(module.__file__).parent)
            if start:
                await plugin.start()
            self.plugins.append(plugin)
            if not required(name):
                from .discovery import snapshot
                snapshot(self.runtime, name, Path(module.__file__).parent if hasattr(module, '__path__') else Path(module.__file__))
            if start:
                self.runtime.mcp.owner_started(plugin)
            self.errors.pop(name, None)
            self.revision = uuid.uuid4().hex
            self.runtime.store.log("info", name, "plugin.enabled")
        except BaseException:
            self.remove_entries(name)
            await self.runtime.mcp.wait_owner_closed(name)
            await self.runtime.workspaces.wait_owner_closed(name)
            await plugin.stop()
            raise

    async def disable(self, identifier, internal=False):
        identifier = canonical(identifier)
        if required(identifier) and not internal:
            raise ValueError('基础能力不能停用')
        plugin = next((item for item in self.plugins if item.id == identifier), None)
        if not plugin:
            return
        owned = {task for instance in self.runtime.agents.instances.values()
            for task, owner in instance.tasks.items() if owner == identifier or instance.id.startswith(identifier + ":")}
        self.plugins.remove(plugin)
        self.remove_entries(identifier)
        tasks = list(set(self.inflight.get(identifier, set())) | owned)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.runtime.mcp.wait_owner_closed(identifier)
        await self.runtime.workspaces.wait_owner_closed(identifier)
        await plugin.stop()
        self.runtime.store.log("info", identifier, "plugin.disabled")

    async def reload(self, identifier):
        await self.disable(identifier, internal=True)
        module_name = ("sakubot.system." if required(identifier) else "sakubot.plugins.") + identifier
        for key in list(sys.modules):
            if key == module_name or key.startswith(module_name + '.'):
                del sys.modules[key]
        # Avoid timestamp-based stale bytecode after a same-second edit.
        from shutil import rmtree
        root = BUILTIN_ROOT / identifier
        if not root.is_dir():
            root = self.runtime.config.root / 'plugins' / identifier
        if root.is_dir():
            for cache in root.rglob('__pycache__'):
                if cache.is_dir() and not cache.is_symlink():
                    rmtree(cache)
        elif (source := root.with_suffix('.py')).is_file():
            Path(importlib.util.cache_from_source(str(source))).unlink(missing_ok=True)
        importlib.invalidate_caches()
        await self.enable(identifier, start=self.runtime.sources_started)

    def installed_catalog(self, *, discovery=False):
        definitions = {}
        preinstalled = set(self.runtime.store.kv_get('preinstalled:state', {}).get('ids', []))
        records = load_sources(self.runtime.store)
        for root in (BUILTIN_ROOT, self.runtime.config.root / "plugins"):
            if not root.is_dir():
                continue
            for path in sorted(root.iterdir()):
                name = path.name if path.is_dir() else path.stem
                if not re.fullmatch(PLUGIN_ID, name):
                    continue
                if name in RETIRED or required(name):
                    continue
                if path.is_dir() and not (path / "__init__.py").is_file():
                    continue
                if path.is_file() and path.suffix != ".py":
                    continue
                manifest = path / "plugin.json" if path.is_dir() else path.with_suffix(".json")
                try:
                    metadata = json.loads(manifest.read_text(encoding='utf-8-sig')) if manifest.is_file() else {}
                except (OSError, ValueError, UnicodeError):
                    metadata = {}
                if name in definitions:
                    continue
                resolved_icon = resolve_icon_file(path, metadata, strict=False) if path.is_dir() and not path.is_symlink() else None
                description = str(metadata.get("summary") or metadata.get("description") or "").strip()
                entry = {"builtin": root == BUILTIN_ROOT, "name": name, "label": str(metadata.get("label") or name),
                    "description": description,
                    "preinstalled": root == self.runtime.config.root / 'plugins' and name in preinstalled,
                    "required": False, "version": str(metadata.get("version") or ""),
                    "program_path": str(path),
                    "shadowed_paths": [str(self.runtime.config.root / "plugins" / name)]
                        if root == BUILTIN_ROOT and (self.runtime.config.root / "plugins" / name).exists() else [],
                    **self.availability(name), "icon": str(metadata.get("icon") or "plugins"),
                    "icon_url": plugin_icon_url(name, resolved_icon[1]) if resolved_icon else "",
                    **icon_style(metadata, bool(resolved_icon and resolved_icon[0] == 'image/svg+xml')),
                    "selected": name in self.runtime.config.settings.plugins, "loaded": self.loaded(name)}
                if discovery:
                    entry['summary'] = description
                elif root != BUILTIN_ROOT:
                    from .plugin_build import describe
                    entry['source'] = describe(records.get(name, {}))
                marketplace = getattr(self.runtime, 'marketplace', None)
                if marketplace is not None and not discovery:
                    source = entry.get('source') or {}
                    update = (None if source.get('development')
                              else marketplace.plugin_update(name, source.get('marketplace')))
                    entry['update_available'] = bool(update)
                    if update:
                        entry['update'] = update
                definitions[name] = entry
        from .plugin_settings import declaration, configuration, missing
        for item in definitions.values():
            if discovery and (item['loaded'] or item['builtin']):
                continue
            spec = declaration(self.runtime, item['name']) if not item['builtin'] else None
            item['has_settings'] = bool(spec)
            try:
                item['configured'] = not spec or not missing(spec, configuration(self.runtime, item['name'], spec)[0])
            except (OSError, ValueError, AttributeError, KeyError, TypeError):
                if not discovery:
                    raise
                item.update(state='unavailable', reason='无法读取插件配置')
                continue
            if spec and not item['configured'] and item['name'] not in self.errors:
                item['state'] = 'pending_configuration'
                item['reason'] = '请完成插件设置'
        return list(definitions.values())

    async def start(self):
        for plugin in list(self.plugins):
            try:
                await plugin.start()
                self.runtime.mcp.owner_started(plugin)
            except Exception as exc:
                await self.disable(plugin.id, internal=True)
                self.errors[plugin.id] = '启动失败（' + type(exc).__name__ + '）'
                self.runtime.store.log('error', plugin.id, 'plugin.failed', data={'error': type(exc).__name__})
                if required(plugin.id):
                    raise RuntimeError('系统基础能力启动失败：' + plugin.id) from exc

    async def stop(self):
        for plugin in reversed(self.plugins):
            self.remove_entries(plugin.id, preserve_leases=True)
            await self.runtime.mcp.wait_owner_closed(plugin.id)
            await self.runtime.workspaces.wait_owner_closed(plugin.id)
            await plugin.stop()
        self.plugins.clear()
