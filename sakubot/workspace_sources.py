"""Plugin-declared Shell destinations and per-invocation selection."""
import asyncio
import re
import uuid
from dataclasses import dataclass

_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}')


@dataclass(frozen=True)
class WorkspaceSource:
    id: str
    owner: str
    name: str
    kind: str
    directory: str
    shell: str
    description: str = ''
    revision: str = ''
    generation: str = ''
    open_connection: object = None

    def public(self, observed):
        return {
            'id': self.id, 'owner': self.owner, 'name': self.name, 'kind': self.kind,
            'directory': self.directory, 'shell': observed.get('shell', self.shell),
            'description': self.description, 'status': observed.get('status', 'unchecked'),
        }


class WorkspaceSources:
    def __init__(self, runtime):
        self.runtime = runtime
        self.local = WorkspaceSource('local', 'workspace', '本地容器', 'local', str(runtime.workspace.root), 'posix')
        self.sources = {'local': self.local}
        self.observed = {'local': {'status': 'ready'}}
        self.retiring = {}

    def replace(self, owner, entries):
        replacement = {}
        for entry in entries:
            identifier = entry.get('id', '')
            if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
                raise ValueError('工作空间声明 ID 无效')
            key = f'{owner}:{identifier}'
            if key in replacement:
                raise ValueError(f'工作空间声明 ID 重复：{identifier}')
            name = entry.get('name', '')
            directory = entry.get('directory', '~')
            description = entry.get('description', '')
            revision = entry.get('revision', '')
            shell = entry.get('shell', 'auto')
            connect = entry.get('open_connection')
            if (entry.get('kind') != 'ssh' or shell not in ('auto', 'posix', 'powershell')
                    or not all(isinstance(value, str) and '\x00' not in value
                               for value in (name, directory, description, revision))
                    or not name.strip() or not directory.strip() or not callable(connect)):
                raise ValueError(f'工作空间声明无效：{identifier}')
            previous = self.sources.get(key)
            same_target = previous and (previous.revision, previous.directory, previous.shell) == (revision, directory, shell)
            generation = previous.generation if same_target else uuid.uuid4().hex
            replacement[key] = WorkspaceSource(
                key, owner, name, 'ssh', directory, shell, description, revision, generation, connect)
        removed = {key for key, source in self.sources.items() if source.owner == owner and key != 'local'
                   and (key not in replacement or replacement[key].generation != source.generation)}
        self.sources = {key: source for key, source in self.sources.items()
                        if key == 'local' or source.owner != owner} | replacement
        if removed:
            for key in removed:
                self.observed.pop(key, None)
            tasks = self.runtime.workspace.shell_runner.retire_sources(removed)
            if tasks:
                retired = self.retiring.setdefault(owner, set())
                retired.update(tasks)
                for task in tasks:
                    task.add_done_callback(retired.discard)

    def remove_owner(self, owner):
        self.replace(owner, ())

    async def wait_owner_closed(self, owner):
        tasks = self.retiring.get(owner)
        if tasks:
            await asyncio.shield(asyncio.gather(*tasks, return_exceptions=True))
        if tasks is not None and not tasks:
            self.retiring.pop(owner, None)

    def observe(self, source, status, *, shell=None):
        current = self.sources.get(source.id)
        if current and current.generation == source.generation:
            state = self.observed.setdefault(source.id, {})
            state['status'] = status
            if shell:
                state['shell'] = shell

    def scope(self, invocation):
        run = self.runtime.current_run or {}
        if run.get('id') == invocation.run_id:
            return (run.get('wake_source', ''), invocation.metadata.get('_reply_location', {}).get('source_id', ''))
        return ()

    def resolve(self, identifier, invocation=None, *, owner=None):
        if not isinstance(identifier, str):
            raise ValueError('工作空间 ID 必须为文本')
        item = self.sources.get(identifier)
        if not item or (owner is not None and item.owner != owner):
            raise ValueError('工作空间不存在或已撤销，请刷新工作空间列表')
        if item is not self.local:
            registry = self.runtime.registry
            allowed = registry.authorized_plugin_ids(invocation) if invocation else None
            if (allowed is not None and item.owner not in allowed) or not registry.availability(item.owner)['available']:
                raise ValueError('当前调用无法使用该工作空间')
        return item

    def effective(self, invocation, identifier=None):
        if identifier is not None:
            return self.resolve(identifier, invocation)
        selection = invocation.workspace_selection
        if selection is None:
            return self.local
        key, generation, scope = selection
        if scope != self.scope(invocation):
            raise ValueError('当前消息来源已变化，请重新切换工作空间')
        item = self.resolve(key, invocation)
        if item.generation != generation:
            raise ValueError('工作空间配置已更新，请重新切换')
        return item

    def message_info(self, invocation):
        try:
            item = self.effective(invocation)
        except ValueError:
            # A stale selection has no effective target until the Agent switches.
            return None
        return f'{item.id} {item.directory}'

    def switch(self, invocation, item):
        if invocation.origin != 'agent':
            raise ValueError('程序调用 workspace_shell 时请显式指定 workspace_id')
        invocation.workspace_selection = None if item is self.local else (item.id, item.generation, self.scope(invocation))
        return {'current': item.public(self.observed.get(item.id, {}))}

    def listing(self, invocation=None):
        registry = self.runtime.registry
        allowed = registry.authorized_plugin_ids(invocation) if invocation else None
        items = []
        for source in self.sources.values():
            if source is not self.local and allowed is not None and source.owner not in allowed:
                continue
            observed = self.observed.get(source.id, {})
            if source is not self.local and not registry.availability(source.owner)['available']:
                observed = {**observed, 'status': 'unavailable'}
            items.append(source.public(observed))
        result = {'items': items}
        if invocation:
            try:
                item = self.effective(invocation)
            except ValueError as exc:
                result.update(current=None, selection_error=str(exc))
            else:
                result['current'] = item.public(self.observed.get(item.id, {}))
        return result
