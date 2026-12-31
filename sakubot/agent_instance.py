import asyncio
import copy
import inspect
import json
import re
import time
import uuid
from contextvars import ContextVar

import jsonschema

from .plugin import Invocation, Tool, temporary_messages
from .injections import injection
from .context_rows import context_row, is_persistent, requirement
from .prompt_policy import header_message
from .personas import managed_persona
from .store import encode


_AGENT_RUN_STACK = ContextVar("sakubot_agent_run_stack", default=())


class AgentInvalidatedError(RuntimeError):
    pass


def _running_here(instance):
    return any(agent is instance and not job.done() for agent, job in _AGENT_RUN_STACK.get())


class AgentWakeTask(asyncio.Task):
    def __init__(self, instance, operation):
        super().__init__(operation, name='agent:' + instance.id)
        self.instance = instance

    def __await__(self):
        if self.instance.id != 'main' and not self.done() and _running_here(self.instance):
            raise ValueError('已提交唤醒，但当前 Agent 不能在自己的运行中等待其结果')
        return super().__await__()


class AgentRunControl:
    def __init__(self, instance, invocation, deadline):
        self.instance, self.invocation, self.deadline = instance, invocation, deadline
        self.slot_held = True
        self.waiting = False

    async def wait_for(self, future):
        self.instance.ensure_active()
        if self.waiting:
            raise ValueError("Agent 已在等待输入")
        loop = asyncio.get_running_loop()
        remaining = max(0, self.deadline.when() - loop.time()) if self.deadline.when() is not None else None
        self.deadline.reschedule(None)
        self.waiting = True
        if self.slot_held:
            self.instance.runtime.agent_slots.release()
            self.slot_held = False
        store = self.instance.runtime.store
        store.execute("UPDATE runs SET status='waiting' WHERE id=? AND status='running'", (self.invocation.run_id,))

        async def resume():
            self.instance.ensure_active()
            await self.instance.runtime.agent_slots.acquire()
            self.slot_held = True
            if remaining is not None:
                self.deadline.reschedule(loop.time() + remaining)
            store.execute("UPDATE runs SET status='running' WHERE id=? AND status='waiting'", (self.invocation.run_id,))
            await self.instance.dispatch("resumed", {"run_id": self.invocation.run_id, "invocation": self.invocation})

        try:
            await self.instance.dispatch("waiting", {"run_id": self.invocation.run_id, "invocation": self.invocation})
            try:
                result = await future
            except Exception:
                await resume()
                raise
            await resume()
            return result
        finally:
            self.waiting = False


class AgentHandle:
    def __init__(self, instance, owner):
        self._instance, self.owner, self._valid = instance, owner, True

    @property
    def instance(self):
        if not self._valid:
            raise AgentInvalidatedError("插件已卸载，Agent 引用已失效")
        self._instance.ensure_active()
        return self._instance

    @property
    def id(self):
        return self.instance.id

    @property
    def instance_id(self):
        return self.instance.generation

    def set_persona(self, prompt):
        instance = self.instance
        instance.ensure_managed()
        instance.managed_prompt = managed_persona(prompt)['prompt']
        instance.service.changed()
        return self

    def with_plugins(self, identifiers=None):
        instance = self.instance
        instance.ensure_managed()
        instance.managed_plugins = managed_persona('validate', identifiers)['visible_plugins']
        instance.service.changed()
        return self

    def with_plugin(self, identifier):
        instance = self.instance
        instance.ensure_managed()
        return self.with_plugins([*(instance.managed_plugins or []), identifier])

    def with_mcp(self, identifiers=None):
        instance = self.instance
        instance.ensure_managed()
        instance.managed_mcp = managed_persona('validate', visible_mcp=identifiers)['visible_mcp']
        instance.service.changed()
        return self

    def with_tools(self, enabled=True):
        if not isinstance(enabled, bool):
            raise ValueError('工具开关必须是布尔值')
        self.instance.tools_enabled = enabled
        return self

    def with_tool_loading(self, mode='deferred'):
        if mode not in ('deferred', 'eager'):
            raise ValueError('工具加载模式仅支持 deferred 或 eager')
        instance = self.instance
        instance.tool_loading = mode
        instance.service.changed()
        return self

    def with_plugin_context(self, enabled=True):
        if not isinstance(enabled, bool):
            raise ValueError('插件上下文开关必须是布尔值')
        self.instance.plugin_context_enabled = enabled
        return self

    def tool(self, name, description, parameters, handler, *, display=None):
        instance = self.instance
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ValueError("函数名无效")
        existing = instance.tools.get(name)
        if existing and existing.plugin_id != self.owner:
            raise ValueError("临时函数名称重复")
        instance.tools[name] = Tool(name, description, parameters or {}, handler, plugin_id=self.owner, display=display)
        return self

    def inject(self, content, role="user", *, temporary=False):
        instance = self.instance
        if instance.resetting:
            raise RuntimeError("Agent 正在重置")
        if role not in ("user", "assistant") or not isinstance(content, str) or len(content) > 200000:
            raise ValueError("上下文无效")
        instance.pending.append({"owner": self.owner, "role": role, "content": content, "_temporary": temporary})
        instance.save_pending()
        return self

    def on(self, event, callback):
        instance = self.instance
        if event not in {"started", "model_request", "tool_call", "tool_round", "completed", "failed", "cancelled", "finished", "compressed", "waiting", "resumed", "reset", "messages_absorbed"}:
            raise ValueError("生命周期事件无效")
        entry = (self.owner, callback)
        if entry not in instance.callbacks.setdefault(event, []):
            instance.callbacks[event].append(entry)
        def unsubscribe():
            # Unbinding remains idempotent after plugin unload invalidates its handle.
            current = instance
            if entry in current.callbacks.get(event, []):
                current.callbacks[event].remove(entry)
        return unsubscribe

    def wake(self, goal="", **kwargs):
        instance = self.instance
        if instance.resetting:
            raise RuntimeError("Agent 正在重置")
        if kwargs.get('insertion', 'queue') not in (('queue', 'boundary', 'next_boundary', 'same_source_boundary') if instance.id == 'main' else ('queue', 'next_boundary')):
            raise ValueError('唤醒插入模式无效')
        if instance.id == 'main':
            from .wake_scheduler import admission
            admission(kwargs.get('insertion', 'queue'), kwargs.get('merge'), kwargs.get('group', ''))
        elif kwargs.get('merge') is not None or kwargs.get('group'):
            raise ValueError('合并策略仅适用于主 Agent')
        injected = instance.take_pending(self.owner)
        task = AgentWakeTask(instance, instance.run(goal, _injected=injected, _owner=self.owner, **kwargs))
        instance.tasks[task] = self.owner
        def finished(job):
            instance.tasks.pop(job, None)
            if instance.ephemeral and instance.active:
                instance.service.remove_fork(instance.id)
            if not job.cancelled():
                job.exception()
        task.add_done_callback(finished)
        return task

    def clear_context(self):
        self.instance.clear_context()

    async def reset(self):
        await self.instance.reset()

    async def wait_for(self, future, *, invocation):
        instance = self.instance
        if invocation.instance is not instance or invocation.control is None:
            raise ValueError("运行实例不匹配")
        return await invocation.control.wait_for(future)


class AgentInstance:
    def __init__(self, service, identifier):
        self.service, self.runtime, self.id = service, service.runtime, identifier
        self.tools, self.callbacks, self.tasks, self.handles = {}, {}, {}, {}
        self.lock, self.reset_lock = asyncio.Lock(), asyncio.Lock()
        self.active, self.resetting = True, False
        self.managed_prompt = ''
        self.managed_plugins = None
        self.managed_mcp = None
        self.tools_enabled = True
        self.tool_loading = 'deferred'
        self.plugin_context_enabled = True
        self.generation = uuid.uuid4().hex
        self.active_wake = None
        self.wake_waiters = {}
        self.fork_source, self.ephemeral = None, False
        self.history = self.runtime.store.kv_get("agent:history:" + identifier, [])
        self.pending = self.runtime.store.kv_get("agent:pending:" + identifier, [])

    @property
    def busy(self):
        return self.lock.locked() or any(not task.done() for task in self.tasks)

    def ensure_active(self):
        if not self.active:
            raise AgentInvalidatedError("Agent 声明已撤销或插件已卸载")

    def ensure_managed(self):
        self.ensure_active()
        if self.service.declarations.get(self.id, {}).get('persona_mode') != 'managed':
            raise ValueError('Agent 未声明自管理人格')

    def bind(self, owner):
        self.ensure_active()
        if owner not in self.handles:
            self.handles[owner] = AgentHandle(self, owner)
        return self.handles[owner]

    def clear_context(self):
        self.ensure_active()
        if self.id == "main":
            raise ValueError("仅非主 Agent 支持清空上下文")
        if self.busy or self.resetting:
            raise ValueError("Agent 运行中")
        self._clear_context()

    def _clear_context(self):
        self.runtime.compression.clear_agent(self.id)
        self.runtime.tool_leases.clear_agent(self.id)
        self.history, self.pending = [], []
        self.save_history()
        self.save_pending()

    async def reset(self):
        self.ensure_active()
        if self.id == "main":
            raise ValueError("仅非主 Agent 支持重置")
        current = asyncio.current_task()
        if current in self.tasks or _running_here(self):
            raise ValueError("不能在当前 Agent 调用中等待重置自身")
        async with self.reset_lock:
            self.ensure_active()
            self.resetting = True
            try:
                jobs = list(self.tasks)
                for task in jobs:
                    task.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
                async with self.lock:
                    self.ensure_active()
                    self._clear_context()
                self.runtime.store.log("info", "agents", "agent.reset", data={"agent_id": self.id, "instance_id": self.generation})
                await self.dispatch("reset", {"instance_id": self.generation})
            finally:
                self.resetting = False

    def save_history(self):
        self.ensure_active()
        self.runtime.store.kv_set("agent:history:" + self.id, self.history)

    def save_pending(self):
        self.ensure_active()
        self.runtime.store.kv_set("agent:pending:" + self.id, [row for row in self.pending if not row.get("_temporary")])

    def take_pending(self, owner=None):
        self.ensure_active()
        taken = [row for row in self.pending if owner is None or row["owner"] == owner]
        self.pending = [] if owner is None else [row for row in self.pending if row["owner"] != owner]
        self.save_pending()
        return [{"role": row["role"], "content": row["content"], **({"_temporary": True} if row.get("_temporary") else {})} for row in taken]

    async def dispatch(self, event, payload):
        if not self.active:
            return
        for owner, callback in list(self.callbacks.get(event, [])):
            if not self.runtime.registry.loaded(owner):
                continue
            try:
                with self.runtime.tool_access.handler(payload.get('invocation'), owner):
                    result = callback({"agent_id": self.id, **payload})
                    if inspect.isawaitable(result):
                        await result
            except Exception as exc:
                self.runtime.store.log("error", owner, "agent.callback.failed", run_id=payload.get("run_id", ""),
                    data={"agent_id": self.id, "event": event, "error": type(exc).__name__})

    def remove_owner(self, owner):
        if not self.active:
            return
        handle = self.handles.pop(owner, None)
        if handle:
            handle._valid = False
        self.tools = {name: tool for name, tool in self.tools.items() if tool.plugin_id != owner}
        self.callbacks = {event: [entry for entry in rows if entry[0] != owner] for event, rows in self.callbacks.items()}
        self.pending = [row for row in self.pending if row["owner"] != owner]
        self.save_pending()
        for task, source in list(self.tasks.items()):
            if source == owner:
                task.cancel()

    def dispose(self):
        self.active = False
        for task in list(self.tasks):
            task.cancel()
        self.tools.clear()
        self.callbacks.clear()

    async def run(self, goal, *, invocation=None, context="", instructions="", persist=True, timeout=300, run_id=None, target=None, metadata=None, temporary_context="", wake_details=None, message_tail=None, insertion='queue', merge=None, group='', _injected=None, _owner=''):
        self.ensure_active()
        if self.ephemeral:
            persist = False
        if insertion not in (('queue', 'boundary', 'next_boundary', 'same_source_boundary') if self.id == 'main' else ('queue', 'next_boundary')):
            raise ValueError('唤醒插入模式无效')
        if not isinstance(instructions, str) or len(instructions) > 200000:
            raise ValueError("本轮任务要求无效")
        if self.id == "main":
            contexts = self.take_pending() if _injected is None else _injected
            if context:
                contexts.append({"role": "user", "content": str(context)})
            if instructions:
                contexts.append({"role": "user", "content": '【本轮任务要求】\n' + instructions, "_temporary": True})
            return await self.runtime.emit("wake", "agent-instance", goal or "处理注入的上下文", target=target,
                meta={**(metadata or {}), "injected_context": contexts, "wake_owner": _owner}, temporary_context=temporary_context,
                wake_details=wake_details, message_tail=message_tail, insertion=insertion, merge=merge, group=group)
        if merge is not None or group:
            raise ValueError('合并策略仅适用于主 Agent')
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 200000:
            raise ValueError("Agent 任务无效")
        temporary_messages(temporary_context)
        from .wake_content import details_text, friendly_time
        from .message_tail import categories as tail_categories, normalize as normalize_tail, message as tail_message
        wake_details = details_text((metadata or {}).get('wake_details', '') if wake_details is None else wake_details)
        message_tail = normalize_tail((metadata or {}).get('message_tail') if message_tail is None else message_tail)
        tail_categories(details=wake_details, message_tail=message_tail, source=_owner or self.id)
        requested_at = time.time()
        queued_insertion_id = None
        if insertion == 'next_boundary' and self.active_wake:
            identifier = uuid.uuid4().hex
            active_run = self.active_wake
            payload = {'goal': goal, 'context': context, 'instructions': instructions,
                'temporary_context': temporary_context, 'injected': _injected or [],
                'metadata': metadata or {}, 'wake_details': wake_details, 'message_tail': message_tail}
            future = asyncio.get_running_loop().create_future()
            self.runtime.store.execute("INSERT INTO agent_wake_insertions VALUES (?,?,?,?,?,'pending',?)",
                (identifier, self.id, active_run, _owner, encode(payload), time.time()))
            self.wake_waiters[identifier] = future
            try:
                outcome = await asyncio.shield(future)
                if outcome is not None:
                    return {**outcome, 'absorbed': True, 'insertion_id': identifier}
                queued_insertion_id = identifier
            except asyncio.CancelledError:
                self.runtime.store.execute("UPDATE agent_wake_insertions SET status='cancelled' WHERE id=? AND status='pending'", (identifier,))
                raise
            finally:
                self.wake_waiters.pop(identifier, None)
        async with self.lock:
            self.ensure_active()
            run_id = run_id or "agent:" + uuid.uuid4().hex
            target = target or (invocation.target if invocation else self.runtime.main_target())
            inv = Invocation(run_id, target, actor=invocation.actor if invocation else "",
                task_id=invocation.task_id if invocation else "", agent_id=self.id, instance=self)
            inv.metadata["data"] = copy.deepcopy(metadata or {})
            inv.metadata['wake_goal'] = goal
            inv.metadata['direct_wakes'] = [{'goal': goal, 'metadata': copy.deepcopy(metadata or {}),
                                             'wake_details': wake_details, 'message_tail': message_tail, 'at': requested_at}]
            if self.ephemeral:
                inv.send_result_to_source = False
            profile = self.runtime.prepare_agent(inv)
            history_rows = [{**row, '_history': True} for row in copy.deepcopy(self.history)] if persist or self.ephemeral else []
            if self.fork_source == 'main':
                from .main_message_tools import install as install_message_tools
                install_message_tools(self.runtime, inv)
            injected = self.take_pending() if _injected is None else _injected
            inv.temporary_context.extend(
                injection(row['content'], source=_owner or self.id, category='data', role=row['role'])
                for row in injected if row.get('_temporary')
            )
            pending = [context_row({'role': row['role'], 'content': row['content']}, 'pending',
                                   source=row.get('owner', '')) for row in injected if not row.get('_temporary')]
            messages = [header_message(inv.metadata["_prompt_header"]), *history_rows, *pending]
            if context:
                messages.append(context_row({"role": "user", "content": str(context)}, 'wake_context',
                                            source=_owner or self.id))
            for value in (temporary_context, instructions):
                if value:
                    inv.temporary_context.append(requirement(value, _owner or self.id))
            messages.append(context_row(
                tail_message(goal, when=friendly_time(requested_at), details=wake_details,
                             message_tail=message_tail, source=_owner or self.id, identifier=run_id),
                'wake', source=_owner or self.id))
            self.runtime.store.execute("INSERT INTO runs (id,event_id,started,status,trace,error) VALUES (?,NULL,?,'running',?,'')", (run_id, time.time(), encode({'agent_id': self.id, 'wake_goal': goal, 'agent_profile': {'name': profile['name']}})))
            job = asyncio.current_task()
            self.runtime.agent_jobs.setdefault(self.id, set()).add(job)
            self.active_wake = run_id
            token = _AGENT_RUN_STACK.set((*_AGENT_RUN_STACK.get(), (self, job)))
            started_at = time.time()
            status, error = 'done', ''
            try:
                async with asyncio.timeout(timeout):
                    await self.dispatch("started", {"run_id": run_id, "started_at": started_at, "invocation": inv})
                await self.runtime.agent_slots.acquire()
                try:
                    async with asyncio.timeout(timeout) as deadline:
                        inv.control = AgentRunControl(self, inv, deadline)
                        try:
                            await self.runtime.collect_wake_context(inv)
                            await self.runtime.recall_for_wake(inv, goal)
                            result, usage = await self.runtime.agent_loop(messages, inv)
                        finally:
                            self.active_wake = None
                finally:
                    if inv.control is None or inv.control.slot_held:
                        self.runtime.agent_slots.release()
                        if inv.control:
                            inv.control.slot_held = False
                outcome = {"run_id": run_id, "agent_id": self.id, "instance_id": self.generation,
                    "result": result, "usage": usage, "data": inv.metadata["data"]}
                self.runtime.store.execute("UPDATE runs SET status='done',finished=? WHERE id=?", (time.time(), run_id))
                if persist:
                    self.history = [{key: value for key, value in row.items() if key not in ('_context', '_history')}
                                    for row in messages if row.get("role") != "system" and is_persistent(row)]
                    self.save_history()
                if queued_insertion_id:
                    self.runtime.store.execute("UPDATE agent_wake_insertions SET status='done',run_id=? WHERE id=? AND status='queued'", (run_id, queued_insertion_id))
                self.finish_insertions(run_id, outcome)
                await self.dispatch("completed", {**outcome, "invocation": inv})
                return outcome
            except BaseException as exc:
                self.active_wake = None
                if queued_insertion_id:
                    self.runtime.store.execute("UPDATE agent_wake_insertions SET status='interrupted',run_id=? WHERE id=? AND status='queued'", (run_id, queued_insertion_id))
                self.finish_insertions(run_id, error=exc)
                status = "interrupted" if isinstance(exc, asyncio.CancelledError) else "failed"
                error = "Agent 已中断" if status == "interrupted" else str(exc)[:500] if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
                self.runtime.store.execute("UPDATE runs SET status=?,finished=?,error=? WHERE id=?", (status, time.time(), error, run_id))
                self.runtime.store.log("warning" if status == "interrupted" else "error", "agents", "agent." + status, run_id=run_id,
                    data={"agent_id": self.id, "error": error})
                await self.dispatch("cancelled" if status == "interrupted" else "failed", {"run_id": run_id, "error": error, "invocation": inv})
                raise
            finally:
                _AGENT_RUN_STACK.reset(token)
                self.active_wake = None
                self.runtime.agent_jobs.get(self.id, set()).discard(job)
                finished_at = time.time()
                self.runtime.store.execute('UPDATE runs SET finished=? WHERE id=?', (finished_at, run_id))
                try:
                    await self.dispatch('finished', {
                        'run_id': run_id, 'started_at': started_at, 'finished_at': finished_at,
                        'status': status, 'error': error, 'invocation': inv,
                    })
                finally:
                    if self.ephemeral:
                        self.service.remove_fork(self.id)

    def finish_insertions(self, run_id, outcome=None, error=None):
        rows = self.runtime.store.rows("SELECT id,status FROM agent_wake_insertions WHERE agent_id=? AND run_id=? AND status IN ('pending','running')", (self.id, run_id))
        for row in rows:
            absorbed = row['status'] == 'running'
            status = ('interrupted' if error else 'done') if absorbed else 'queued'
            self.runtime.store.execute('UPDATE agent_wake_insertions SET status=? WHERE id=?', (status, row['id']))
            waiter = self.wake_waiters.get(row['id'])
            if waiter and not waiter.done():
                if absorbed and error:
                    waiter.set_exception(RuntimeError('合并的唤醒未完成：' + type(error).__name__))
                else:
                    waiter.set_result(outcome if absorbed else None)
