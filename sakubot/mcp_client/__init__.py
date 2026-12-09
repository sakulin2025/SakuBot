"""Framework MCP client; manual configuration and owned plugin declarations."""
import asyncio
import json
import uuid
import weakref

from .configuration import validate, names
from .connection import Connection
from .sources import manual_source, plugin_source
from .streams import stdio_transport


class MCPClientService:
    id = 'mcp'

    def __init__(self, runtime):
        self.runtime = runtime
        self.path = runtime.config.root / 'mcp.json'
        self.rows, self.overrides = [], {}
        self.manual, self.managed, self.owner_refs = {}, {}, {}
        self.ready_owners = set()
        self.revoked_owners = weakref.WeakSet()
        self.connections, self.closing = {}, {}
        self.lock, self.connection_lock = asyncio.Lock(), asyncio.Lock()
        self.changed = asyncio.Event()
        self.worker = None
        self.started = False
        self.revision, self.error = uuid.uuid4().hex, ''
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig')) if self.path.is_file() else {'servers': []}
            if not isinstance(data, dict) or not isinstance(data.get('servers'), list):
                raise ValueError('MCP 配置必须包含服务器数组')
            self.rows = [validate(row) for row in data['servers']]
            if len({row['id'] for row in self.rows}) != len(self.rows):
                raise ValueError('MCP 服务器 ID 重复')
            self.overrides = data.get('managed_overrides', {})
            if not isinstance(self.overrides, dict):
                raise ValueError('MCP 运维配置无效')
            for key, value in self.overrides.items():
                if (not isinstance(key, str) or not isinstance(value, dict)
                        or type(value.get('paused', False)) is not bool
                        or not isinstance(value.get('tools', '*'), str)
                        or not isinstance(value.get('excluded_tools', []), list)
                        or any(not isinstance(item, str) for item in value.get('excluded_tools', []))):
                    raise ValueError('MCP 运维配置无效')
            self.sync_manual()
        except (OSError, ValueError, TypeError):
            self.rows, self.overrides, self.manual = [], {}, {}
            self.error = 'MCP 配置读取失败，请检查 /data/mcp.json'

    @property
    def workspace(self):
        return self.runtime.workspace

    def artifact(self, path):
        from ..artifacts import publish
        return publish(self, path)

    def preview_images(self, invocation, paths):
        from ..artifacts import preview_images
        return preview_images(self, invocation, paths, 'MCP 工具返回的图片')

    def sources(self):
        return {**self.manual, **self.managed}

    def source(self, identifier):
        source = self.sources().get(identifier)
        if source is None:
            raise ValueError('MCP 连接不存在，请先查询实际 ID')
        return source

    def sync_manual(self):
        updated = {}
        for row in self.rows:
            source = manual_source(row)
            previous = self.manual.get(source.id)
            if previous and previous.signature == source.signature:
                previous.row.clear()
                previous.row.update(source.row)
                source = previous
            updated[source.id] = source
        self.manual = updated

    def save(self):
        data = {'servers': self.rows, 'managed_overrides': self.overrides}
        self.runtime.config.atomic(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.revision, self.error = uuid.uuid4().hex, ''

    def manage_sources(self, owner, entries):
        if owner in self.revoked_owners or (owner.id in self.owner_refs and self.owner_refs[owner.id] is not owner):
            raise ValueError('插件声明引用已失效')
        if not isinstance(entries, (list, tuple)):
            raise ValueError('MCP 声明须为完整列表')
        updated = {}
        for entry in entries:
            source = plugin_source(owner, entry)
            if source.id in updated:
                raise ValueError('MCP 声明 ID 重复')
            previous = self.managed.get(source.id)
            updated[source.id] = previous if previous and previous.owner is owner and previous.signature == source.signature else source
        old = {key: value for key, value in self.managed.items() if value.owner_id == owner.id}
        self.managed = {key: value for key, value in self.managed.items() if value.owner_id != owner.id}
        self.managed.update(updated)
        self.owner_refs[owner.id] = owner
        for key, source in old.items():
            if updated.get(key) is not source:
                self.retire(key)
        if old != updated:
            self.revision = uuid.uuid4().hex
        self.changed.set()
        return list(updated)

    def owner_started(self, owner):
        if self.owner_refs.get(owner.id) is owner:
            self.ready_owners.add(owner)
            self.changed.set()

    def remove_owner(self, owner_id):
        owner = self.owner_refs.pop(owner_id, None)
        if owner:
            self.ready_owners.discard(owner)
            self.revoked_owners.add(owner)
        for key, source in list(self.managed.items()):
            if source.owner_id == owner_id:
                self.managed.pop(key)
                self.retire(key)
        self.revision = uuid.uuid4().hex
        self.changed.set()

    def effective_enabled(self, source):
        return (self.sources().get(source.id) is source and source.row['enabled']
                and not (source.owner and self.overrides.get(source.id, {}).get('paused', False))
                and (not source.owner or (source.owner in self.ready_owners
                     and self.runtime.registry.loaded(source.owner_id)
                     and self.runtime.registry.availability(source.owner_id)['available'])))

    def allowed(self, source, invocation):
        if self.sources().get(source.id) is not source:
            return False
        if invocation.origin in ('dashboard', 'script', 'plugin'):
            return True
        agents = self.runtime.agents
        actor = agents.source_of(invocation.agent_id)
        allowed = names(source.row['allowed_agents'])
        if '*' not in allowed and actor not in allowed:
            return False
        selected = agents.visible_mcp(actor)
        profile = invocation.metadata.get('agent_profile')
        initial = profile.get('_visible_mcp') if profile else agents.visible_mcp(invocation.agent_id)
        return ((selected is None or source.id in selected)
                and (initial is None or source.id in initial))

    def visibility_catalog(self, agent_id='main'):
        actor = self.runtime.agents.source_of(agent_id)
        result = []
        for source in self.sources().values():
            connection = self.connections.get(source.id)
            allowed = names(source.row['allowed_agents'])
            result.append({'id': source.id, 'name': source.row['name'],
                           'enabled': self.effective_enabled(source),
                           'ready': bool(connection and connection.ready),
                           'allowed': '*' in allowed or actor in allowed,
                           'managed_by': source.owner_id if source.owner else ''})
        return result

    def publish(self, connection, entries):
        if self.connections.get(connection.source.id) is not connection:
            return
        if entries and (not connection.active or not self.effective_enabled(connection.source)):
            return
        self.runtime.registry.replace_tools(self.id, entries, group=connection.source.group)

    def retire(self, identifier):
        connection = self.connections.pop(identifier, None)
        if not connection:
            return
        connection.active = False
        self.runtime.registry.replace_tools(self.id, [], group=connection.source.group)
        task = asyncio.create_task(connection.stop(), name='mcp-close:' + identifier)
        tasks = self.closing.setdefault(connection.source.owner_id, set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def wait_owner_closed(self, owner_id=None):
        while True:
            tasks = [task for owner, jobs in self.closing.items() if owner_id is None or owner == owner_id for task in list(jobs)]
            if not tasks:
                return
            await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)

    async def reconcile(self):
        async with self.connection_lock:
            sources = self.sources()
            for key, connection in list(self.connections.items()):
                if sources.get(key) is not connection.source or not self.effective_enabled(connection.source):
                    self.retire(key)
            await self.wait_owner_closed()
            for connection in self.connections.values():
                connection.sync_tools()
            if self.started:
                for source in self.sources().values():
                    if source.id not in self.connections and self.effective_enabled(source):
                        connection = Connection(self, source)
                        self.connections[source.id] = connection
                        connection.task = asyncio.create_task(connection.run(), name='mcp:' + source.id)

    async def run(self):
        while True:
            await self.changed.wait()
            self.changed.clear()
            try:
                await self.reconcile()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.error = 'MCP 连接协调失败（' + type(exc).__name__ + '）'
                self.runtime.store.log('error', 'mcp', 'mcp.reconcile.failed', data={'error': type(exc).__name__})
                await asyncio.sleep(1)
                self.changed.set()

    async def start(self):
        async with self.lock:
            from .agent_tools import register
            self.started = True
            self.runtime.registry.tool_sources[self.id] = 'MCP'
            register(self)
            self.worker = asyncio.create_task(self.run(), name='mcp-connections')
            self.changed.set()

    async def stop(self):
        async with self.lock:
            self.started = False
            if self.worker:
                self.worker.cancel()
                await asyncio.gather(self.worker, return_exceptions=True)
                self.worker = None
            for key in list(self.connections):
                self.retire(key)
            await self.wait_owner_closed()
            for owner in self.owner_refs.values():
                self.revoked_owners.add(owner)
            self.managed.clear()
            self.owner_refs.clear()
            self.ready_owners.clear()
            registry = self.runtime.registry
            registry.tools = {name: tool for name, tool in registry.tools.items() if tool.plugin_id != self.id}
            registry.tool_sources.pop(self.id, None)
            registry.revision = uuid.uuid4().hex

    def state(self):
        from .actions import state
        return state(self)

    async def action(self, payload):
        from .actions import action
        return await action(self, payload)

    async def servers(self, invocation, arguments):
        from .agent_tools import source_info
        return {'servers': [source_info(self, source) for source in self.sources().values() if self.allowed(source, invocation)]}
