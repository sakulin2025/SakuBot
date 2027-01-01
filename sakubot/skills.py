"""Skill discovery, executable manifests and caller-scoped dependencies."""
import hashlib
import re
import uuid
from pathlib import Path

import yaml

from .workspace import safe_path, text_page
from .store import encode
from .components import canonical
from .skill_manifest import declarations, keywords


class Skills:
    def __init__(self, runtime):
        self.runtime = runtime
        self.root = runtime.config.root / 'skills'
        self.root.mkdir(parents=True, exist_ok=True)
        self.declarations = {}
        self.functions = {}
        self._plugin_roots = {}
        self._automatic = set()
        self._removed = set()
        self._issues = {}
        from .skill_search import SkillSearch
        from .skill_execution import SkillRunner
        self.searcher = SkillSearch(self)
        self.runner = SkillRunner(self)

    def declare(self, owner, identifier, directory):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', identifier):
            raise ValueError('技能 ID 无效')
        directory = Path(directory).resolve()
        self.metadata(owner, identifier, directory)
        full_id = owner + '.' + identifier
        self.declarations[full_id] = (owner, identifier, directory)
        self._automatic.discard(full_id)
        self._removed.discard(full_id)
        self._resolved(full_id)
        self.runtime.registry.revision = uuid.uuid4().hex
        return owner + '.' + identifier

    def discover(self, owner, directory):
        root = Path(directory) / 'skills'
        self._plugin_roots[owner] = root
        self._scan(owner, root)
        # Keep failed candidates: a transient file read must not unregister a skill.
        for key in sorted(self._automatic):
            if self.declarations[key][0] == owner:
                self._read_candidate(*self.declarations[key])

    @property
    def errors(self):
        return [{key: value for key, value in issue.items() if key != 'owner'}
                for _, issue in sorted(self._issues.items())
                if not issue['owner'] or self.runtime.registry.loaded(issue['owner'])]

    def _failed(self, owner, identifier, exc, *, phase='read'):
        if isinstance(exc, OSError):
            reason = '文件读取失败（' + type(exc).__name__ + '）'
        elif isinstance(exc, yaml.YAMLError):
            reason = 'YAML 元数据无效'
            mark = getattr(exc, 'problem_mark', None)
            if mark is not None:
                reason += '，第 ' + str(mark.line + 1) + ' 行'
        elif isinstance(exc, UnicodeError):
            reason = '文件不是有效的 UTF-8 文本'
        else:
            reason = str(exc)[:300]
        issue = {'id': identifier, 'owner': owner, 'error': reason, 'phase': phase, 'retryable': True}
        if self._issues.get(identifier) != issue:
            self._issues[identifier] = issue
            self.runtime.registry.revision = uuid.uuid4().hex
            self.runtime.store.log('warning', owner or 'skills', 'skill.invalid',
                                   data={key: value for key, value in issue.items() if key != 'owner'})

    def _resolved(self, identifier):
        issue = self._issues.pop(identifier, None)
        if issue is not None:
            self.runtime.registry.revision = uuid.uuid4().hex
            self.runtime.store.log('info', issue['owner'] or 'skills', 'skill.recovered', data={'id': identifier})

    def _scan(self, owner, root):
        scan_id = owner + '.*'
        try:
            children = sorted(root.iterdir())
        except FileNotFoundError as exc:
            if any(key.startswith(owner + '.') for key in self._automatic):
                self._failed(owner, scan_id, exc, phase='discover')
            return
        except OSError as exc:
            self._failed(owner, scan_id, exc, phase='discover')
            return
        self._resolved(scan_id)
        present = {owner + '.' + item.name for item in children}
        changed = False
        for key in list(self._automatic):
            if key.startswith(owner + '.') and key not in present:
                self.declarations.pop(key, None)
                self._automatic.discard(key)
                self._issues.pop(key, None)
                changed = True
        for item in children:
            full_id = owner + '.' + item.name
            if full_id in self._removed or (full_id in self.declarations and full_id not in self._automatic):
                continue
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', item.name):
                continue
            try:
                usable = not item.is_symlink() and item.is_dir()
                # Auxiliary directories are not skills. Once discovered, however,
                # retain the candidate even if its manifest is temporarily missing.
                if usable and full_id not in self._automatic and not (item / 'SKILL.md').is_file():
                    continue
            except OSError as exc:
                self._failed(owner, full_id, exc, phase='discover')
                continue
            if usable:
                entry = (owner, item.name, item)
                if self.declarations.get(full_id) != entry:
                    self.declarations[full_id] = entry
                    changed = True
                self._automatic.add(full_id)
            elif full_id in self._automatic:
                self.declarations.pop(full_id, None)
                self._automatic.discard(full_id)
                self._issues.pop(full_id, None)
                changed = True
        if changed:
            self.runtime.registry.revision = uuid.uuid4().hex

    def _read_candidate(self, owner, identifier, directory):
        full_id = (owner or 'local') + '.' + identifier
        try:
            row = self.metadata(owner, identifier, directory)
        except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
            self._failed(owner, full_id, exc)
            return None
        self._resolved(full_id)
        return row

    def remove(self, owner, identifier):
        full_id = owner + '.' + identifier
        self.declarations.pop(full_id, None)
        self._automatic.discard(full_id)
        self._removed.add(full_id)
        self._issues.pop(full_id, None)
        self.runtime.registry.revision = uuid.uuid4().hex

    def remove_owner(self, owner):
        self.declarations = {key: value for key, value in self.declarations.items() if value[0] != owner}
        self._plugin_roots.pop(owner, None)
        self._automatic = {key for key in self._automatic if not key.startswith(owner + '.')}
        self._removed = {key for key in self._removed if not key.startswith(owner + '.')}
        self._issues = {key: value for key, value in self._issues.items() if value['owner'] != owner}
        self.functions = {key: value for key, value in self.functions.items() if value.owner != owner}

    def register_function(self, owner, skill, name, description, parameters, handler, *, audience='all', display=None):
        from .skill_functions import register
        register(self, owner, skill, name, description, parameters, handler, audience=audience, display=display)

    def function_allowed(self, function, invocation=None, *, execute=False):
        from .skill_functions import allowed
        return bool(function and allowed(self, function, invocation, execute=execute))

    @staticmethod
    def metadata(owner, identifier, directory):
        path = safe_path(directory, 'SKILL.md', allow_root=False)
        if not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ValueError('技能缺少 SKILL.md 或文件过大')
        content = path.read_text(encoding='utf-8-sig')
        if owner:
            content = content.replace('{{plugin_id}}', owner)
        parts = re.split(r'^---\s*$', content, maxsplit=2, flags=re.M)
        if len(parts) != 3 or parts[0].strip():
            raise ValueError('SKILL.md 需要 YAML 元数据')
        data = yaml.safe_load(parts[1])
        if not isinstance(data, dict):
            raise ValueError('技能元数据无效')
        name, description = data.get('name'), data.get('description')
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or not isinstance(description, str) or not description.strip() or len(description) > 2000:
            raise ValueError('技能需要 name 和 description')
        return {'id': (owner or 'local') + '.' + identifier, 'name': name.strip(), 'description': description.strip(),
            'plugin_id': owner, 'source': owner or 'local', 'version': hashlib.sha256(content.encode()).hexdigest(),
            'content': content, 'body': parts[2].lstrip(), 'keywords': keywords(data),
            'functions': declarations(data, directory)}

    def catalog(self, visible=None):
        for owner, root in list(self._plugin_roots.items()):
            if self.runtime.registry.loaded(owner) and (visible is None or owner in visible):
                self._scan(owner, root)
        records = [entry for entry in self.declarations.values()
            if self.runtime.registry.loaded(entry[0]) and (visible is None or entry[0] in visible)]
        try:
            local = sorted(self.root.iterdir())
        except OSError as exc:
            self._failed('', 'local.*', exc, phase='discover')
        else:
            self._resolved('local.*')
            present = {'local.' + path.name for path in local}
            for key, issue in list(self._issues.items()):
                if not issue['owner'] and key not in present:
                    self._issues.pop(key, None)
            for directory in local:
                if (directory.is_dir() and not directory.is_symlink()
                        and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', directory.name)
                        and ((directory / 'SKILL.md').is_file() or 'local.' + directory.name in self._issues)):
                    records.append(('', directory.name, directory))
        result = []
        for owner, identifier, directory in records:
            row = self._read_candidate(owner, identifier, directory)
            if row is not None:
                result.append({**{key: value for key, value in row.items() if key not in ('content', 'body', 'functions')},
                               'entries': list(row['functions'])})
        return sorted(result, key=lambda row: row['id'])

    def _record(self, identifier, visible=None):
        owner, dot, name = identifier.partition(".")
        identifier = canonical(owner) + dot + name
        record = next((row for row in self.catalog(visible) if row['id'] == identifier), None)
        if not record:
            raise ValueError('技能不存在或当前人格不可见')
        directory = self.declarations[identifier][2] if record['plugin_id'] else safe_path(self.root, identifier[len('local.'):], allow_root=False)
        return self.metadata(record['plugin_id'], identifier.split('.', 1)[1], directory), directory

    def read(self, identifier, visible=None, *, invocation=None):
        record, directory = self._record(identifier, visible)
        if invocation is not None:
            self.runtime.registry.resolve_skill_call(invocation, 'skill_read', record)
        files = []
        for path in directory.rglob('*'):
            if path.is_file() and not path.is_symlink():
                try:
                    relative = path.relative_to(directory).as_posix()
                    safe_path(directory, relative, allow_root=False)
                    if relative != 'SKILL.md':
                        files.append(relative)
                except ValueError:
                    continue
            if len(files) >= 500:
                break
        return {**record, 'functions': self.entries(record, invocation), 'directory': str(directory), 'files': sorted(files)}

    def entries(self, record, invocation=None):
        result = {}
        from .skill_functions import enabled
        for name, spec in record['functions'].items():
            backend = self.functions.get((record['id'], spec['backend'])) if spec['backend'] else None
            available = self.function_allowed(backend, invocation) if spec['backend'] else (
                invocation is None or enabled(self.runtime, invocation))
            for requirement in spec['requires']:
                skill, function = requirement.split(':', 1)
                with self.runtime.tool_access.handler(invocation, record['plugin_id'], program=bool(spec['path'])):
                    available = available and self.function_allowed(self.functions.get((skill, function)), invocation)
            parameters = spec['parameters'] if spec['parameters'] is not None else (
                backend.parameters if backend and self.function_allowed(backend, invocation) else {'type': 'object', 'properties': {}, 'additionalProperties': False})
            result[name] = {**spec, 'parameters': parameters,
                            'description': spec['description'] or (backend.description if backend and available else ''),
                            'audience': backend.audience if backend else 'all', 'available': available}
        return result

    async def search(self, query, visible, *, mode='hybrid', limit=5):
        return await self.searcher.search(query, visible, mode=mode, limit=limit)

    async def run(self, invocation, identifier, entry, arguments):
        return await self.runner.run(invocation, identifier, entry, arguments)

    async def call(self, invocation, skill, func, args):
        return await self.runner.run(invocation, skill, func, args)

    def read_file(self, identifier, path, offset=0, limit=200, visible=None):
        record, directory = self._record(identifier, visible)
        page = text_page(safe_path(directory, path, allow_root=False), offset, limit)
        if record['plugin_id']:
            page['content'] = page['content'].replace('{{plugin_id}}', record['plugin_id'])
        return {'id': record['id'], 'path': path, **page}

    def index(self, visible):
        return encode({'total': len(self.catalog(visible)),
                       'discovery': 'skill_search → skill_read → skill_tool；工具按插件或 MCP 服务器整组 tool_search → tool_load。'})
