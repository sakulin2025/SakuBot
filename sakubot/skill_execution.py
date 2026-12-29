"""Direct skill-function invocation, separate from model tool registration/loading."""
import asyncio
import contextvars
import hashlib
import json
import os
import signal
import sys
import time
import uuid
from pathlib import Path
from sakubot.plugin_dependencies import paths as dependency_paths

import jsonschema

from .skill_functions import enabled
from .store import encode
from .tool_display import ToolDisplay
from .workspace import safe_path

MAX_PACKET = 1024 * 1024
STACK = contextvars.ContextVar('skill_call_stack', default=())


class SkillRunner:
    def __init__(self, skills):
        self.skills, self.runtime = skills, skills.runtime
        self.locks = {}
        self.slots = asyncio.Semaphore(8)
        self.runtime.store.execute('''CREATE TABLE IF NOT EXISTS skill_runs (
            id TEXT PRIMARY KEY, skill_id TEXT NOT NULL, entry TEXT NOT NULL, agent_id TEXT NOT NULL,
            parent_run TEXT NOT NULL, status TEXT NOT NULL, started REAL NOT NULL, finished REAL,
            version TEXT NOT NULL, output TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
            logs TEXT NOT NULL DEFAULT '')''')
        self.runtime.store.execute("UPDATE skill_runs SET status='interrupted',finished=?,error=? WHERE status='running'",
                                   (time.time(), '进程已重启；外部操作结果可能未知，不自动重放'))

    def record(self, invocation, skill):
        if not enabled(self.runtime, invocation):
            raise ValueError('当前 Agent 已禁用能力调用')
        visible = self.runtime.registry.visible_plugin_ids(invocation)
        if 'skills' not in visible:
            raise ValueError('技能接口未启用')
        return self.skills._record(skill, visible)

    async def native(self, invocation, function, args):
        if not self.skills.function_allowed(function, invocation, execute=True):
            raise ValueError('技能函数已撤销、不可用或未授权')
        jsonschema.validate(args, function.parameters)
        with self.runtime.tool_access.handler(invocation, function.owner):
            return await function.handler(invocation, args)

    async def run(self, invocation, skill, func, args):
        record, directory = self.record(invocation, skill)
        if func not in record['functions']:
            raise ValueError('技能函数不存在，请读取 skill_read 的 functions')
        spec = self.skills.entries(record, invocation)[func]
        if not spec['available']:
            raise ValueError('技能函数未注册、不可用或超出当前 Agent 权限')
        backend = self.skills.functions.get((record['id'], spec['backend'])) if spec['backend'] else None
        presentation = {'label': func}
        if backend and backend.display:
            presentation.update(backend.display.initial())
        if label := spec.get('label'):
            presentation.update(ToolDisplay(label=label).initial())
        try:
            jsonschema.validate(args, spec['parameters'])
            if backend and backend.display:
                presentation.update(backend.display.on_match(args))
        finally:
            self.runtime.registry.resolve_skill_call(invocation, 'skill_tool', record, func, display=presentation)
        dependencies = {item: self.skills.functions.get(tuple(item.split(':', 1))) for item in spec['requires']}
        stack = STACK.get()
        if stack and stack[0][0] != invocation.run_id:
            stack = ()
        marker = (invocation.run_id, record['id'], func)
        if marker in stack or len(stack) >= 8:
            raise ValueError('技能调用循环或嵌套过深')
        lock = self.locks.setdefault((record['id'], func), asyncio.Lock())
        token = STACK.set((*stack, marker))
        try:
            # Nested native calls do not consume another global execution slot.
            if len(STACK.get()) > 1:
                async with lock:
                    return await self.execute(invocation, record, directory, func, spec, args, backend, dependencies)
            async with lock, self.slots:
                return await self.execute(invocation, record, directory, func, spec, args, backend, dependencies)
        finally:
            STACK.reset(token)

    async def execute(self, invocation, record, directory, func, spec, args, backend, dependencies):
        if spec['path']:
            with self.runtime.tool_access.handler(invocation, record['plugin_id'], program=True):
                return await self._execute(invocation, record, directory, func, spec, args, backend, dependencies)
        return await self._execute(invocation, record, directory, func, spec, args, backend, dependencies)

    async def _execute(self, invocation, record, directory, func, spec, args, backend, dependencies):
        store, registry = self.runtime.store, self.runtime.registry
        source, path = '', None
        if spec['path']:
            path = safe_path(directory, spec['path'], allow_root=False)
            source = path.read_text(encoding='utf-8-sig')
        version = hashlib.sha256((record['version'] + source + encode(spec['parameters'])).encode()).hexdigest()
        run_id = 'skill:' + uuid.uuid4().hex
        state_key = 'skill:state:' + record['id'] + ':' + func
        data_dir = self.runtime.config.root / 'skill_data' / record['id'] / func
        data_dir.mkdir(parents=True, exist_ok=True)
        def check():
            current, location = self.record(invocation, record['id'])
            if current != record or location != directory:
                raise ValueError('技能声明已变化，请重新读取')
            if backend and not self.skills.function_allowed(backend, invocation):
                raise ValueError('技能后端或权限已撤销')
            if path and path.read_text(encoding='utf-8-sig') != source:
                raise ValueError('技能脚本已变化')
            if any(not self.skills.function_allowed(value, invocation) for value in dependencies.values()):
                raise ValueError('技能依赖或调用权限已撤销')
        check()
        store.execute('INSERT INTO skill_runs(id,skill_id,entry,agent_id,parent_run,status,started,version) VALUES (?,?,?,?,?,?,?,?)',
                      (run_id, record['id'], func, invocation.agent_id, invocation.run_id, 'running', time.time(), version))
        task = asyncio.current_task()
        owner = record['plugin_id'] or 'skills'
        registry.inflight.setdefault(owner, set()).add(task)
        def log(value):
            store.execute('UPDATE skill_runs SET logs=substr(logs || ?, -65536) WHERE id=?', (str(value) + '\n', run_id))
        try:
            async with asyncio.timeout(spec['timeout']):
                if backend:
                    with registry.skill_tool_target(invocation, backend, args):
                        result = await self.native(invocation, backend, args)
                else:
                    boot = {'run_id': run_id, 'skill_id': record['id'], 'func': func,
                            'agent_id': invocation.agent_id, 'workspace': str(self.runtime.workspace.root),
                            'data_dir': str(data_dir), 'args': args, 'state': store.kv_get(state_key, {}),
                            'code_path': str(path), 'source': source, 'callable': spec['callable']}
                    result = await self.script(invocation, boot, state_key, dependencies, check, log)
                check()
            encoded = encode(result)
            store.execute("UPDATE skill_runs SET status='done',finished=?,output=? WHERE id=?", (time.time(), encoded, run_id))
            response = {'run_id': run_id, 'skill': record['id'], 'func': func}
            if len(encoded) <= 12000:
                return {**response, 'result': result}
            relative = 'skill_results/' + run_id.split(':')[1] + '/result.json'
            target = safe_path(self.runtime.workspace.root, relative, allow_root=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(encoded, encoding='utf-8')
            return {**response, 'truncated': True, 'result_path': relative, 'result_chars': len(encoded), 'preview': encoded[:6000]}
        except BaseException as exc:
            status = 'interrupted' if isinstance(exc, asyncio.CancelledError) else 'timed_out' if isinstance(exc, TimeoutError) else 'failed'
            error = '技能超时，外部操作结果可能未知，不自动重放' if isinstance(exc, TimeoutError) else str(exc)[:2000] or type(exc).__name__
            store.execute('UPDATE skill_runs SET status=?,finished=?,error=? WHERE id=?', (status, time.time(), error, run_id))
            if isinstance(exc, TimeoutError):
                raise RuntimeError(error) from None
            raise
        finally:
            registry.inflight.get(owner, set()).discard(task)

    async def script(self, invocation, boot, state_key, dependencies, check, log):
        process, stderr_task = None, None
        if len(encode(boot).encode()) > MAX_PACKET:
            raise ValueError('技能脚本输入超过 1 MiB')
        try:
            env = {key: value for key, value in os.environ.items() if key in ('PATH', 'TZ', 'HOME', 'LANG', 'LC_ALL', 'USER', 'LOGNAME', 'SYSTEMROOT')}
            env.update(PYTHONUNBUFFERED='1', PYTHONDONTWRITEBYTECODE='1',
                       PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parent.parent), *dependency_paths(self.runtime.config.root)]))
            process = await asyncio.create_subprocess_exec(sys.executable, '-P', '-m', 'sakubot.skill_worker',
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                cwd=self.runtime.workspace.root, env=env, start_new_session=os.name != 'nt', limit=MAX_PACKET)
            async def stderr():
                while data := await process.stderr.read(4096):
                    log(data.decode(errors='replace'))
            stderr_task = asyncio.create_task(stderr())
            process.stdin.write((encode(boot) + '\n').encode())
            await process.stdin.drain()
            while raw := await process.stdout.readline():
                check()
                packet = json.loads(raw)
                op = packet.get('op')
                if op == 'result':
                    return packet.get('result')
                if op == 'failed':
                    raise RuntimeError('技能脚本失败：' + str(packet.get('error', ''))[:1000])
                if op == 'log':
                    log(packet.get('message', ''))
                    continue
                if op == 'state':
                    values = packet.get('values')
                    if not isinstance(values, dict) or len(encode(values).encode()) > 65536:
                        raise ValueError('技能状态须为不超过 64 KiB 的对象')
                    self.runtime.store.kv_set(state_key, values)
                    continue
                try:
                    key = str(packet.get('skill', '')) + ':' + str(packet.get('func', ''))
                    if op != 'call' or key not in dependencies:
                        raise ValueError('技能脚本只能调用 requires 中声明的原生技能函数')
                    result = await self.native(invocation, dependencies[key], packet.get('args', {}))
                    response = {'id': packet.get('id'), 'ok': True, 'result': result}
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    response = {'id': packet.get('id'), 'ok': False, 'error': str(exc)[:1000] if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__}
                if len(encode(response).encode()) > MAX_PACKET:
                    response = {'id': packet.get('id'), 'ok': False, 'error': '结果超过 1 MiB，请分页查询'}
                process.stdin.write((encode(response) + '\n').encode())
                await process.stdin.drain()
            raise RuntimeError('技能脚本未返回结果')
        finally:
            if process:
                try:
                    if os.name != 'nt':
                        os.killpg(process.pid, signal.SIGKILL)
                    elif process.returncode is None:
                        process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
            if stderr_task:
                await asyncio.gather(stderr_task, return_exceptions=True)
