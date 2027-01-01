import asyncio
import contextlib
import copy
import inspect
from itertools import count
import json
import time
import uuid
from urllib.parse import urlsplit

from .model import Model
from .plugin import Invocation, Registry, ToolResultError, temporary_messages
from .injections import injection, ordered
from .context_rows import context_row, describe, requirement, transient_row
from .wake_messages import event_rows
from .prompt_policy import (agent_header, header_message,
                            trace_context, wake_context)
from .request_prefix import RequestPrefixDiagnostics
from .store import encode
from .components import required
from .personas import Personas
from .agents import Agents
from .compression import Compression
from .workspace import Workspace
from .workspace_sources import WorkspaceSources
from .skills import Skills
from .live import Live
from .chat import Chat
from .conversation import Conversation
from .delivery import Deliveries
from .automation.service import Scripts
from .control import Control
from .failed_requests import FailedRequests
from .status_metrics import StatusMetrics
from .main_activity import MainActivity
from .idle_compression import IdleCompression
from .update_check import UpdateChecker
from .plugin_marketplace import PluginMarketplace


class Runtime:
    def __init__(self, config, store):
        self.config, self.store = config, store
        from .tool_access import ToolAccess
        self.tool_access = ToolAccess(self)
        self.personas = Personas(store, config)
        self.registry = Registry()
        self.live = Live()
        self.conversation = Conversation(self)
        self.deliveries = Deliveries(self)
        self.chat = Chat(self)
        self.failed_requests = FailedRequests(self)
        self.store.on_event = self.chat.event
        self.store.on_log = lambda row: self.live.publish('activity', activity=row) if row['run_id'] else None
        self.workspace = Workspace(config.root / 'workspace', store)
        self.workspaces = WorkspaceSources(self)
        self.skills = Skills(self)
        from .tool_leases import ToolLeases
        self.tool_leases = ToolLeases(self)
        from .mcp_client import MCPClientService
        self.mcp = MCPClientService(self)
        from .calendar import CalendarService
        self.calendar = CalendarService(self)
        self.scripts = Scripts(self)
        from .states import States
        self.states = States(self)
        from .apis import APIService
        self.apis = APIService(self)
        self.agents = Agents(self)
        self.compression = Compression(self)
        self.personas.in_use = self.agents.persona_in_use
        self.personas.changed = self.personas_changed
        self.agent_jobs = {}
        self.agent_slots = asyncio.Semaphore(config.settings.agent_concurrency)
        self.model = None
        self.jobs = []
        self.main_job = None
        self.main_stopping = False
        self.sources_started = False
        self.current_run = None
        self.error = ""
        self.changed = asyncio.Event()
        from .console_state import ConsoleState
        self.console_state = ConsoleState()
        self.control = Control(self)
        self.metrics=StatusMetrics(self)
        self.request_prefix = RequestPrefixDiagnostics()
        self.main_activity = MainActivity(self)
        self.idle_compression = IdleCompression(self)
        self.update_check = UpdateChecker(store)
        self.marketplace = PluginMarketplace(self)
        self._update_wake = asyncio.Event()

    async def start(self, strict=False):
        self.states.pause_events()
        self.main_activity.recover()
        self.agents.reset()
        self.agent_slots = asyncio.Semaphore(self.config.settings.agent_concurrency)
        self.registry = Registry()
        self.model = Model(self.config.settings)
        self.apis.catalog.managed.clear()
        self.apis.catalog.legacy.clear()
        self.apis.catalog.reindex()
        self.metrics.seed()
        try:
            from . import plugin_dependencies, preinstalled
            from .control.development import recover_exit
            recover_exit(self.config.root, self.store)
            preinstalled.bootstrap(self.config, self.store)
            self.model.settings = self.config.settings
            await plugin_dependencies.restore(self.config.root, self.store, preinstalled.bundle_ids())
            self.registry.tool_sources[self.mcp.id] = "MCP"
            await self.registry.load(self)
            from .tts_voices import catalog
            catalog(self)
            await self.registry.start()
            await self.mcp.start()
            self.states.establish_baseline()
            self.sources_started = True
            self.scripts.start()
            from .artifacts import cleanup_loop
            self.jobs = [asyncio.create_task(self.deliveries.worker(), name="notifications"), asyncio.create_task(cleanup_loop(self.config.root), name="artifact-cleanup")]
            self.jobs.append(asyncio.create_task(self.idle_compression.run(), name='idle-compression'))
            self._update_wake.set()
            self.jobs.append(asyncio.create_task(self.update_check_loop(), name='update-check'))
            await self.sync_main_worker()
            self.error = ""
            self.store.log("info", "runtime", "runtime.started", data={"enabled": self.config.settings.enabled})
        except Exception as exc:
            self.states.pause_events()
            await self.mcp.stop()
            await self.registry.stop()
            self.error = "插件加载失败（" + type(exc).__name__ + "），Agent 已暂停，可在设置页修复"
            self.store.log("error", "runtime", "runtime.failed", data={"error": type(exc).__name__})
            if strict:
                raise
        self.control.start()

    async def sync_main_worker(self):
        if self.main_stopping:
            return
        if self.config.settings.ready():
            if self.main_job is None or self.main_job.done():
                self.main_job = asyncio.create_task(self.worker(), name="main-agent")
        elif self.main_job is not None:
            self.main_job.cancel()
            await asyncio.gather(self.main_job, return_exceptions=True)
            self.main_job = None

    async def set_main_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("状态无效")
        settings = self.config.settings.model_copy(deep=True)
        settings.enabled = enabled
        if enabled:
            self.agents.snapshot("main")
        self.config.save(settings)
        self.model.settings = settings
        await self.sync_main_worker()
        self.agents.changed()
        self.idle_compression.notify()
        self.store.log("info", "agents", "main.enabled" if enabled else "main.disabled")

    async def stop_main_run(self, run_id):
        if self.current_run and self.current_run['id'] == run_id and self.current_run.get('kind') == 'compression':
            task = self.compression.manual_job
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return {'stopped': True, 'run_id': run_id}
        if not isinstance(run_id, str) or not run_id:
            raise ValueError('运行 ID 无效')
        if self.main_stopping or not self.current_run or self.current_run['id'] != run_id:
            return {'stopped': False, 'run_id': run_id}
        job = self.main_job
        if job is None or job.done():
            return {'stopped': False, 'run_id': run_id}
        self.main_stopping = True
        self.store.log('warning', 'agent', 'agent.stop_requested', run_id=run_id)
        try:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            if self.main_job is job:
                self.main_job = None
        finally:
            self.main_stopping = False
        await self.sync_main_worker()
        return {'stopped': True, 'run_id': run_id}

    def clear_main_context(self):
        instance = self.agents.get('main')
        if self.current_run or instance.busy or instance.resetting or self.store.one(
                "SELECT id FROM events WHERE kind='wake' AND status='pending' AND (expires=0 OR expires>?) LIMIT 1", (time.time(),)):
            raise RuntimeError('主对话正在运行或有待处理消息')
        cutoff = self.store.one('SELECT coalesce(max(id),0) AS id FROM events')['id']
        boundary = {'cutoff': cutoff, 'revision': self.chat.boundary()['revision'] + 1, 'at': time.time()}
        # Retain audit rows, but exclude earlier events from prompts and the chat page.
        with self.store.db:
            for key, value in (
                ('agent:main-summary', {'cutoff': cutoff, 'text': ''}),
                ('agent:history:main', []), ('agent:pending:main', []),
                ('chat:boundary', boundary),
            ):
                self.store.db.execute('INSERT OR REPLACE INTO kv(key,value) VALUES (?,?)', (key, encode(value)))
        self.compression.clear_agent("main")
        self.tool_leases.clear_agent('main')
        instance.history, instance.pending = [], []
        self.store.log('warning', 'agents', 'context.cleared', data={'agent_id': 'main', 'cutoff': cutoff})
        self.live.models.clear()
        self.live.publish('context.cleared', agent_id='main', **boundary)
        return {'ok': True}

    async def stop(self):
        self.apis.requests.interrupt(None, '框架正在停止')
        await self.control.stop()
        if self.main_job is not None:
            self.main_job.cancel()
            await asyncio.gather(self.main_job, return_exceptions=True)
            self.main_job = None
        self.sources_started = False
        self.states.pause_events()
        for task in self.jobs:
            task.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
        self.jobs = []
        await self.scripts.stop()
        await self.conversation.stop()
        await self.mcp.stop()
        await self.registry.stop()
        await self.workspace.shell_runner.stop()
        self.agents.reset()
        agent_jobs = {task for tasks in self.agent_jobs.values() for task in tasks if task is not asyncio.current_task()}
        for task in agent_jobs:
            task.cancel()
        await asyncio.gather(*agent_jobs, return_exceptions=True)
        self.agent_jobs.clear()
        if self.model:
            await self.model.close()

    @staticmethod
    def main_target():
        return 'main'

    def validate_target(self, target):
        if not isinstance(target, str) or not target or len(target) > 256 or any(ord(char) < 32 for char in target):
            raise ValueError('事件目标无效')
        return target

    async def emit(self, kind, source, content, *, actor="", label="", target="", meta=None,
                   uid=None, priority=20, expires=0, include_context=False, temporary_context="", send_result_to_source=True, insertion='queue', merge=None, group='', wake_details=None, message_tail=None):
        if kind not in ("context", "wake", "notify"):
            raise ValueError("事件类型仅支持 context / wake / notify")
        if not isinstance(content, str) or len(content) > 200000:
            raise ValueError("事件正文必须为文本，最多200000字符")
        target = self.main_target() if not target or target == 'owner' else target
        self.validate_target(target)
        if not isinstance(send_result_to_source, bool) or (kind == 'context' and not send_result_to_source):
            raise ValueError('结果投递设置仅支持 wake / notify 布尔值')
        if (kind != 'wake' or target != 'main') and (insertion != 'queue' or merge is not None or group):
            raise ValueError('唤醒插入模式无效')
        if wake_details is not None and kind != 'wake':
            raise ValueError('附加资料仅用于 wake')
        from .message_tail import normalize as normalize_tail
        meta = dict(meta or {})
        saved_tail = meta.pop('message_tail', None)
        tail = normalize_tail(saved_tail if message_tail is None else message_tail)
        if tail:
            meta['message_tail'] = tail
        if kind == 'wake':
            from .wake_content import details_text
            meta = dict(meta or {})
            extra = details_text(meta.pop('wake_details', '') if wake_details is None else wake_details)
            if extra:
                meta['wake_details'] = extra
            else:
                meta.pop('wake_details', None)
        from .message_tail import categories as tail_categories
        tail_categories(details=meta.get('wake_details', ''), message_tail=tail, source=source)
        uid = uid or uuid.uuid4().hex
        if kind == 'notify':
            if not content.strip():
                raise ValueError('通知文字不能为空')
            if target == 'main':
                row = await self.conversation.notify(content, source=source, response_id='notify:' + uid,
                    send_to_source=send_result_to_source, include_context=include_context, meta=meta)
                return {'id': row['id'], 'uid': uid, 'kind': kind}
            row = self.store.event('notify', source, content, target=target, uid='notify:' + uid,
                meta={**(meta or {}), 'role': 'assistant', 'exclude_context': not include_context, 'send_result_to_source': send_result_to_source})
            delivery_id = 'notify:' + uid
            self.deliveries.enqueue(target, content, delivery_id)
            return {'id': row['id'], 'uid': uid, 'kind': kind, 'delivery_id': delivery_id}
        if temporary_context:
            temporary_messages(temporary_context)
            if kind != 'wake':
                raise ValueError('临时上下文仅用于 wake')
            meta = {**(meta or {}), 'temporary_context': temporary_context}
        if kind == 'wake':
            meta = {**(meta or {}), 'send_result_to_source': send_result_to_source}
            for key in ('source_risk_warning', 'source_change_notice', 'wake_merge', 'wake_group', 'insertion_run_id', 'absorbed_run_id', 'absorbed_at', 'insertion_mode', 'wake_submitted', 'wake_request_id', 'wake_run_id'):
                meta.pop(key, None)
            if target == 'main':
                from .wake_scheduler import admission
                meta.update(admission(insertion, merge, group))
        row = self.store.event(kind, source, content, actor=actor, label=label, target=target,
            meta=meta, uid=uid, priority=priority, expires=expires)
        if kind == 'wake' and target == 'main':
            self.idle_compression.wake_arrived()
        self.changed.set()
        if kind == 'wake':
            self.store.log('info', source, 'event.queued', data={'event_id': row['id'], 'target': target})
        return {'id': row['id'], 'uid': uid, 'kind': kind, 'status': row['status']}

    def cancel_wake(self, identifier):
        column = 'id' if isinstance(identifier, int) else 'uid'
        row = self.store.one('SELECT id,uid,kind,status,source FROM events WHERE '+column+'=?', (identifier,))
        if not row or row['kind'] != 'wake':
            return {'cancelled': False, 'status': row['status'] if row else 'missing'}
        changed = self.store.execute("UPDATE events SET status='cancelled',meta=json_set(meta,'$.exclude_context',json('true')) WHERE id=? AND status='pending' AND kind='wake'", (row['id'],)).rowcount
        status = 'cancelled' if changed else row['status']
        if changed:
            self.store.log('info', row['source'], 'event.cancelled', data={'event_id': row['id'], 'uid': row['uid']})
            self.live.publish('event.cancelled', event_id=row['id'], uid=row['uid'])
            self.idle_compression.notify()
        return {'id': row['id'], 'uid': row['uid'], 'cancelled': bool(changed), 'status': status}

    async def deliver_reply(self, invocation, result):
        await self.conversation.respond(result, invocation=invocation,
            response_id=invocation.metadata.get('response_id', invocation.run_id + ':final'), exclude=[source for source, texts in invocation.metadata.get('sent_source_texts', {}).items() if result in texts])

    def personas_changed(self, identifier):
        self.agents.changed()
        avatar = self.personas.avatar(identifier)
        if self.current_run and self.current_run.get('persona_id') == identifier:
            self.current_run['persona_avatar'] = avatar
        self.live.publish('persona.avatar', persona_id=identifier, persona_avatar=avatar)

    def persona_chat_fields(self, profile):
        profile = profile if isinstance(profile, dict) else {}
        persona_id = profile.get('effective_persona_id') or profile.get('persona_id') or ''
        if not isinstance(persona_id, str):
            persona_id = ''
        persona_name = profile.get('persona_name') or ''
        if profile.get('persona_mode') == 'managed' and profile.get('name'):
            persona_name = profile['name']
        if not isinstance(persona_name, str):
            persona_name = ''
        return {'persona_id': persona_id, 'persona_name': persona_name,
                'persona_avatar': self.personas.avatar(persona_id)}

    def prepare_agent(self, inv):
        if "agent_profile" not in inv.metadata:
            profile = self.agents.snapshot(inv.agent_id)
            inv.metadata["agent_profile"] = profile
            inv.metadata["_model_settings"] = self.config.settings.model_copy(deep=True)
            inv.metadata['_main_tools_epoch'] = self.tool_access.fork_epoch
            profile['_main_tools_allowed'] = self.tool_access.main_identity(inv)
            profile['_tool_loading'] = 'eager' if self.registry.eager_tools(inv) else 'deferred'
            inv.metadata["_prompt_header"] = agent_header(profile, self.agents.is_main(inv.agent_id))
            inv.persona_id = profile["effective_persona_id"]
            inv.model_id = profile["effective_model_id"]
        profile = inv.metadata["agent_profile"]
        if self.current_run and self.current_run.get('id') == inv.run_id:
            self.current_run.update(self.persona_chat_fields(profile))
        return profile

    async def run_agent(self, identifier, goal, *, invocation, context="", run_id=None):
        owner = self.agents.raw(identifier)["plugin_id"]
        return await self.agents.get(identifier, owner).wake(goal, invocation=invocation, context=context, run_id=run_id)

    async def recall_for_wake(self, inv, query):
        """Recall from the original wake text, before model-message packaging."""
        if inv.instance and not inv.instance.plugin_context_enabled:
            return
        visible = self.registry.visible_plugin_ids(inv)
        for plugin in self.registry.plugins:
            callback = getattr(plugin, 'recall_for_wake', None)
            if plugin.id not in visible or not callback:
                continue
            try:
                context = await asyncio.wait_for(callback(inv, query), timeout=15)
                if context:
                    event_ids = inv.metadata.get('_recall_event_ids')
                    if event_ids:
                        context = '关联消息 ' + ', '.join(map(str, event_ids)) + ' 的检索资料：\n' + context
                    inv.inject_context(context, source=plugin.id, category='data', role='user')
            except Exception as exc:
                self.store.log('warning', plugin.id, 'memory.recall.failed', run_id=inv.run_id, data={'error': type(exc).__name__})

    async def collect_wake_context(self, inv):
        if inv.instance and not inv.instance.plugin_context_enabled:
            return
        visible = self.registry.visible_plugin_ids(inv)
        for plugin in self.registry.plugins:
            if plugin.id not in visible:
                continue
            callback = getattr(plugin, 'wake_context', None)
            if not callback:
                continue
            try:
                result = callback(inv)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                self.store.log('warning', plugin.id, 'plugin.wake_context.failed', run_id=inv.run_id, data={'error': type(exc).__name__})

    def wake_messages(self, event):
        return event_rows(event, source_change_enabled=self.config.settings.conversation.source_change_enabled)

    async def notify_main_source_wakes(self, inv, batch):
        from .main_source_wakes import contacts
        events = contacts(self, inv, batch)
        if not events:
            return
        visible = self.registry.visible_plugin_ids(inv)
        for plugin in self.registry.plugins:
            callback = getattr(plugin, 'on_main_source_wakes', None)
            if not callback or plugin.id not in visible:
                continue
            try:
                value = callback(inv, [event.copy() for event in events])
                if inspect.isawaitable(value):
                    await value
            except Exception as exc:
                self.store.log('warning', plugin.id, 'plugin.main_source_wakes.failed',
                               run_id=inv.run_id, data={'error': type(exc).__name__})

    async def prepare_wake_batch(self, messages, inv):
        if inv.agent_id != 'main':
            self.absorb_wakes(messages, inv)
            return
        # A snapshot is prepared as one batch. Messages arriving during asynchronous
        # preparation are drained again before the actual model request is built.
        while True:
            self.absorb_wakes(messages, inv)
            batch = inv.metadata.pop('_wake_unprepared', [])
            if not batch:
                return
            absorbed = [row for row in batch if row['id'] != inv.metadata['_main_event_id']]
            if absorbed:
                payload = {'run_id': inv.run_id, 'events': copy.deepcopy(absorbed), 'invocation': inv}
                await inv.instance.dispatch('messages_absorbed', payload)
                for plugin in self.registry.plugins:
                    callback = getattr(plugin, 'on_messages_absorbed', None)
                    if callback and plugin.id in self.registry.visible_plugin_ids(inv):
                        try:
                            value = callback(inv, copy.deepcopy(absorbed))
                            if inspect.isawaitable(value):
                                await value
                        except Exception as exc:
                            self.store.log('warning', plugin.id, 'plugin.absorbed.failed', run_id=inv.run_id, data={'error': type(exc).__name__})
            await self.notify_main_source_wakes(inv, batch)
            # Share the query budget across events so later messages are represented.
            budget = max(1, 20000 // len(batch))
            queries = [row['text'][:budget] for row in batch]
            inv.metadata['_recall_event_ids'] = [row['id'] for row in batch]
            try:
                await self.recall_for_wake(inv, '\n'.join(queries)[:20000])
            finally:
                inv.metadata.pop('_recall_event_ids', None)

    def main_history(self, exclude_event_id=0):
        from .main_context import load
        return load(self, exclude_event_id)

    def prompt(self, event, inv):
        self.prepare_agent(inv)
        memo, candidates = self.main_history(event['id'])
        instance = self.agents.get("main")
        injected = instance.take_pending()
        inv.temporary_context.extend(injection(row['content'], source=event['source'], category='data', role=row['role']) for row in injected if row.get('_temporary'))
        pending = [context_row({'role': row['role'], 'content': row['content']}, 'pending',
                               source=row.get('owner', '')) for row in injected if not row.get('_temporary')]
        from .context_archive import working_summary
        summary = [working_summary(memo["text"])] if memo["text"] else []
        active = self.wake_messages(event)
        inv.metadata['_wake_unprepared'] = [event]
        messages = [header_message(inv.metadata["_prompt_header"]), *summary, *candidates, *pending, *active]
        self.absorb_wakes(messages, inv, startup=True)
        return messages

    def absorb_wakes(self, messages, inv, *, startup=False):
        # Leave fresh work queued while the current run can only produce a final answer.
        if inv.metadata.get('_remaining_tool_rounds') == 0:
            return 0
        if inv.agent_id == 'main':
            from .wake_routing import activate
            from .wake_scheduler import claim_batch
            rows = claim_batch(self, inv, startup=startup)
            for row in rows:
                inv.metadata.setdefault('wake_events', []).append(copy.deepcopy(row))
                row = activate(self, row, inv)
                inv.metadata['wake_events'][-1] = copy.deepcopy(row)
                messages.extend(self.wake_messages(row))
                inv.metadata.setdefault('_wake_unprepared', []).append(row)
                self.chat.event(row)
                self.store.log('info', row['source'], 'event.absorbed', run_id=inv.run_id, data={'event_id': row['id']})
            return len(rows)
        rows = self.store.rows("SELECT * FROM agent_wake_insertions WHERE agent_id=? AND run_id=? AND status='pending' ORDER BY created,id LIMIT 100", (inv.agent_id, inv.run_id))
        for row in rows:
            if not self.store.execute("UPDATE agent_wake_insertions SET status='running' WHERE id=? AND status='pending'", (row['id'],)).rowcount:
                continue
            data = json.loads(row['payload'])
            for item in data.get('injected', []):
                if item.get('role') in ('user', 'assistant') and isinstance(item.get('content'), str):
                    messages.append(context_row({'role': item['role'], 'content': item['content']}, 'pending',
                                                persist=not item.get('_temporary'), source=row['owner']))
            if data.get('context'):
                messages.append(context_row({'role': 'user', 'content': str(data['context'])},
                                            'wake_context', source=row['owner']))
            for value in (data.get('temporary_context'), data.get('instructions')):
                if value:
                    messages.append(requirement(value, row['owner']))
            from .wake_content import friendly_time
            from .message_tail import message as tail_message
            when = row['created']
            inv.metadata.setdefault('direct_wakes', []).append({
                'goal': data['goal'], 'wake_details': data.get('wake_details', ''),
                'message_tail': data.get('message_tail', []),
                'metadata': data.get('metadata', {}), 'at': when,
            })
            messages.append(context_row(tail_message(
                data['goal'], when=friendly_time(when), details=data.get('wake_details', ''),
                message_tail=data.get('message_tail'), source=row['owner'], identifier='insertion:' + row['id']),
                'wake', source=row['owner']))
            self.store.log('info', row['owner'], 'agent.wake.absorbed', run_id=inv.run_id,
                data={'agent_id': inv.agent_id, 'insertion_id': row['id']})
        return len(rows)

    def prompt_environment(self, inv):
        if not self.agents.is_main(inv.agent_id):
            return []
        template = inv.metadata["_model_settings"].wake_prompt_template
        if template:
            from .wake_prompt import context, render
            try:
                rendered = render(template, context(self, inv))
                if rendered:
                    return [injection(rendered, source='framework.wake_prompt', category='environment', role='user')]
            except ValueError as exc:
                self.store.log('warning', 'framework', 'wake_prompt.failed', run_id=inv.run_id,
                               data={'error': str(exc)[:500]})
        return []

    async def agent_loop(self, messages, inv, *, lightweight=False, max_steps=None):
        self.prepare_agent(inv)
        from .progress_policy import ProgressPolicy
        progress = ProgressPolicy(inv, self.config.settings.progress_reminder)
        usage = inv.metadata.pop('_resume_usage',[])
        settings = self.config.settings
        limit = max_steps or (None if settings.unlimited_steps else settings.max_steps)
        remaining = inv.metadata.setdefault('_remaining_tool_rounds', limit)
        for step in count():
            finalizing = remaining == 0
            if inv.instance:
                inv.instance.ensure_active()
            await self.prepare_wake_batch(messages, inv)
            provider, selected = inv.metadata["_model_settings"].selected_model(model_id=inv.model_id)
            if inv.instance:
                await inv.instance.dispatch("model_request", {"run_id": inv.run_id, "step": step+1, "invocation": inv})
            await self.prepare_wake_batch(messages, inv)
            offer_tools = not finalizing and selected and selected.capabilities.tools
            if offer_tools:
                from .tool_groups import prepare as prepare_tools
                await prepare_tools(self, inv)
            available = self.registry.model_tools(inv) if offer_tools else []
            tools = [tool.schema() for tool in available]
            wake_context(messages, inv, self.prompt_environment(inv))
            from . import message_tail as tails
            workspace = self.workspaces.message_info(inv)
            tails.prepare(messages, workspace=workspace)
            if selected and inv.metadata['_model_settings'].compression_enabled:
                await self.compression.compact(messages, inv, tools, request_tail=inv.temporary_next,
                                               workspace=workspace)
            await self.prepare_wake_batch(messages, inv)
            wake_context(messages, inv, self.prompt_environment(inv))
            workspace = self.workspaces.message_info(inv)
            tails.prepare(messages, workspace=workspace)
            available = self.registry.model_tools(inv) if offer_tools else []
            tools = [tool.schema() for tool in available]
            one_shot = [transient_row(row, scope='request') for row in ordered(inv.temporary_next)]
            # Recheck the final batch after wake absorption, tool refresh and trailer restoration.
            if selected:
                await self.compression.compact(messages, inv, tools, trigger='overflow', request_tail=one_shot,
                                               workspace=workspace)
            inv.temporary_next.clear()
            request_messages = [*messages, *one_shot]
            message_sources = [describe(row) for row in request_messages]
            snapshot = [{"plugin_id": tool.plugin_id, **tool.schema()} for tool in available]
            inv.metadata.setdefault("function_snapshots", []).append({"step": step + 1, "at": time.time(),
                "model_id": selected.id if selected else "", "functions": snapshot})
            self.save_trace(inv, messages, usage)
            started = time.monotonic()
            self.store.log("info", "model", "model.request", run_id=inv.run_id,
                data={"step": step + 1, "provider_id": provider.id if provider else "", "model_id": selected.model_id if selected else "", "functions": [tool.name for tool in available]})
            request_id = inv.run_id + ':' + str(step + 1)
            if inv.agent_id == 'main':
                inv.metadata['response_id'] = request_id
                self.conversation.process('model.started', request_id=request_id, run_id=inv.run_id, agent_id=inv.agent_id, step=step + 1)
            async def delta(text):
                self.conversation.process('model.delta', request_id=request_id, run_id=inv.run_id, agent_id=inv.agent_id, text=text)
            request_captured = False

            def capture_request(payload):
                nonlocal request_captured
                positions = tails.freeze(request_messages)
                if inv.agent_id == 'main' and positions:
                    from .main_context import save_tail_history
                    save_tail_history(self, messages, positions)
                self.metrics.request(inv,payload)
                if inv.agent_id == 'main':
                    for event_id in [inv.metadata.get('_main_event_id'), *inv.metadata.get('absorbed_events', [])]:
                        if event_id:
                            changed = self.store.execute("""UPDATE events
                                SET meta=json_set(meta,'$.wake_submitted',json('true'),'$.wake_request_id',?)
                                WHERE id=? AND status='running' AND json_extract(meta,'$.wake_request_id') IS NULL""",
                                (request_id, event_id)).rowcount
                            if changed:
                                self.chat.event(self.store.one('SELECT * FROM events WHERE id=?', (event_id,)))
                prefix = self.request_prefix.capture(inv.agent_id, inv.run_id, payload, request_messages,
                                                     baseline_id=self.agents.source_of(inv.agent_id),
                                                     model_key=(provider.id, selected.id) if provider and selected else '')
                if not inv.metadata.get('_request_attempt'):
                    trace_context(inv, request_messages, step + 1)
                inv.metadata.setdefault('api_requests', []).append({'step': step + 1, 'at': time.time(),
                    'attempt': inv.metadata.get('_request_attempt', 0), 'body': copy.deepcopy(payload),
                    'message_sources': message_sources,
                    'message_tails': [tails.describe(row) for row in request_messages], 'prefix': prefix})
                self.save_trace(inv, messages, usage)
                request_captured = True
            inv.metadata['retry_checkpoint']={'failed':False,'temporary_context':copy.deepcopy(inv.temporary_context),
                'one_shot':copy.deepcopy(one_shot),'send_result_to_source':inv.send_result_to_source,
                'routing':self.failed_requests.routing_checkpoint(inv),
                'metadata':{key:copy.deepcopy(inv.metadata[key]) for key in
                    ('_remaining_tool_rounds','_prompt_state','_wake_started_at','wake_events','absorbed_events','progress_reporting',
                     '_trust_origin','_trust_tainted','sent_source_texts','_tool_context') if key in inv.metadata}}
            async def notice(kind):
                if inv.agent_id!='main':return
                key='_model_notice_'+kind
                if inv.metadata.get(key):return
                inv.metadata[key]=True
                try:
                    field = 'retry_notice' if kind == 'retry' else 'failure_notice'
                    text = self.personas.get(inv.persona_id)[field].strip()
                    if text:
                        response_id='model-notice:'+inv.run_id+':'+kind
                        await self.conversation.notify(text, source='model', response_id=response_id,
                                                       invocation=inv, meta={'model_notice': kind})
                except Exception as problem:
                    self.store.log('warning','model','retry.notice.failed',run_id=inv.run_id,data={'error':type(problem).__name__})
            async def retry_attempt(attempt):
                inv.metadata['_request_attempt'] = attempt
                if attempt:
                    current = self.registry.model_tools(inv) if offer_tools else []
                    tools[:] = [tool.schema() for tool in current]
                    if inv.agent_id == 'main':
                        self.conversation.process('model.started', request_id=request_id, run_id=inv.run_id,
                                                  agent_id=inv.agent_id, step=step+1, attempt=attempt)
            async def retry_request(exc,attempt,wait,reason):
                self.store.log('warning','model','model.retry',run_id=inv.run_id,
                    data={'step':step+1,'attempt':attempt,'delay':wait,'reason':reason,'details':getattr(exc,'details',{})})
                inv.metadata.setdefault('model_errors',[]).append({'step':step+1,'attempt':attempt,'retrying':True,'details':getattr(exc,'details',{}),'error':str(exc)[:2000]})
                await notice('retry')
            async def failed_request(exc,retryable,attempt,reason):
                await notice('exhausted' if retryable else 'fatal')
            try:
                message, used = await self.model.complete(request_messages, tools, model_id=inv.model_id,
                    prompt_header=inv.metadata["_prompt_header"],
                    on_delta=delta if inv.agent_id == 'main' else None, on_request=capture_request, settings=inv.metadata["_model_settings"],
                    on_retry=retry_request,on_failure=failed_request,on_attempt=retry_attempt)
                inv.metadata['_model_responses'] = inv.metadata.get('_model_responses', 0) + 1
                if inv.agent_id == 'main':
                    self.conversation.process('model.completed', request_id=request_id, run_id=inv.run_id, agent_id=inv.agent_id)
            except BaseException as exc:
                inv.metadata['retry_checkpoint']['failed'] = request_captured and not isinstance(exc, asyncio.CancelledError)
                if inv.agent_id == 'main':
                    self.conversation.process('model.failed', request_id=request_id, run_id=inv.run_id, agent_id=inv.agent_id)

                self.store.log("error", "model", "model.failed", run_id=inv.run_id, data={"error": str(exc)[:500] if isinstance(exc, RuntimeError) else type(exc).__name__, "details": getattr(exc, "details", {}), "step": step + 1, "duration_ms": round((time.monotonic() - started) * 1000)})
                inv.metadata.setdefault("model_errors", []).append({"step": step + 1, "details": getattr(exc, "details", {}), "error": str(exc)[:2000]})
                self.save_trace(inv, messages, usage)
                raise
            self.store.log("info", "model", "model.completed", run_id=inv.run_id,
                data={"step": step + 1, "duration_ms": round((time.monotonic() - started) * 1000), "usage": used})
            self.compression.calibrate(inv.model_id, request_messages, tools, used)
            self.metrics.completed(inv,used)
            usage.append(used)
            if finalizing:
                # Ignore unsolicited tool calls even if a provider returns them without declarations.
                message.pop('tool_calls', None)
                message.pop('function_call', None)
                if not (message.get('content') or '').strip():
                    message['content'] = '已达到本轮工具调用上限，模型未返回文字回复。'
            messages.append(context_row(message, 'assistant'))
            calls = message.get("tool_calls") or []
            if not calls:
                inv.metadata['result'] = message.get('content') or ''
            self.save_trace(inv, messages, usage)
            if not calls:
                if not finalizing and self.absorb_wakes(messages, inv):
                    continue
                return message.get("content") or "", usage
            if remaining is not None:
                remaining -= 1
                inv.metadata['_remaining_tool_rounds'] = remaining
            rejection = progress.rejection(calls)
            require_first_send = bool(progress.enabled and progress.settings.mode == "require" and progress.due())
            for call_index, call in enumerate(calls):
                tool_started = time.monotonic()
                result = None
                inv.call_id = call["id"]
                try:
                    function = call["function"]
                    with self.tool_access.model_call(inv):
                        result = await self.registry.call(function["name"], function["arguments"], inv, rejection=rejection)
                    content = encode(result)
                except ToolResultError as exc:
                    content = encode(exc.result)
                except Exception as exc:
                    # Tool validation and deliberate ValueErrors may be displayed; never leak remote exception headers.
                    content = encode({"error": str(exc)[:500] if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__,
                                      "note": "无自动重试；执行结果不明时先检查状态。"})
                if not rejection:
                    progress.completed(call['function']['name'], time.monotonic() - tool_started, result)
                if require_first_send and call_index == 0 and not (isinstance(result, dict) and result.get('submitted') is True):
                    rejection = '本工具未执行：本批首项未成功提交进展消息，请先修正 message_send 或 workspace_shell_wait 的参数并重试。'
                content = content[:20000]
                if remaining != 0 and call_index == len(calls) - 1:
                    reminder = progress.reminder()
                    if reminder:
                        # Ephemeral suffix: preserve raw tool results and stable history.
                        inv.temporary_next.append({'role': 'system', 'content': reminder, '_temporary': True})
                messages.append(context_row({"role": "tool", "tool_call_id": call["id"], "content": content},
                                            "tool", source=call["function"]["name"]))
                self.save_trace(inv, messages, usage)
            from .wake_routing import flush_source_notices
            flush_source_notices(inv, messages)
            # Never insert user/context messages between an assistant tool-call batch
            # and its complete set of results. Re-evaluate using the newly selected source.
            self.absorb_wakes(messages, inv)
            self.save_trace(inv, messages, usage)
            if inv.instance:
                await inv.instance.dispatch('tool_round', {'run_id': inv.run_id, 'step': step + 1,
                    'calls': calls, 'invocation': inv})
            if remaining == 0:
                inv.inject_temporary(
                    '本轮已达到工具调用轮数上限，无法继续调用工具。请根据已有结果直接用文字回复用户，'
                    '说明已完成的工作和结果。如有未完成的事项，请如实说明。不要发起或模拟工具调用。',
                    source='framework.tool_round_limit', priority=100)

    def first_request_summary(self, inv):
        """Lightweight card summary for the first model request of this run."""
        snapshots = inv.metadata.get('function_snapshots') or []
        snapshot = next((item for item in snapshots if item.get('step') == 1), {})
        contexts = inv.metadata.get('temporary_contexts') or []
        return {
            'injection_count': sum(len(item.get('messages') or []) for item in contexts if item.get('step') == 1),
            'tool_count': len(snapshot.get('functions') or []),
        }

    def save_trace(self, inv, messages, usage):
        summary = self.first_request_summary(inv)
        self.store.execute("UPDATE runs SET trace=?, summary=? WHERE id=?", (encode({"messages": messages, "usage": usage,
            "retry_checkpoint": inv.metadata.get("retry_checkpoint"), "resumed_from_run": inv.metadata.get("resumed_from_run"),
            "temporary_contexts": inv.metadata.get("temporary_contexts", []),
            "function_snapshots": inv.metadata.get("function_snapshots", []), "compressions": inv.metadata.get("compressions", []),
            "progress_reporting": inv.metadata.get("progress_reporting", {}),
            "model_errors": inv.metadata.get("model_errors", []), "api_requests": inv.metadata.get("api_requests", []), "wake_goal": inv.metadata.get("wake_goal", ""),
            **({"result": inv.metadata["result"]} if "result" in inv.metadata else {}),
            "persona_id": inv.persona_id, "agent_id": inv.agent_id, "model_id": inv.model_id,
            "instance_id": inv.instance.generation if inv.instance else "",
            "agent_profile": {key: value for key, value in inv.metadata.get("agent_profile", {}).items() if key != "prompt" and not key.startswith("_")}}), encode(summary), inv.run_id))

    async def worker(self):
        while True:
            if ((self.current_run or {}).get('compression_trigger') == 'idle'
                    and self.main_activity.has_pending()):
                self.idle_compression.wake_arrived()
            if not self.config.settings.ready() or self.control.quiescing() or (self.current_run and self.current_run.get('kind') == 'compression'):
                await asyncio.sleep(.25)
                continue
            event = self.store.claim()
            if not event:
                self.changed.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.changed.wait(), 1)
                continue
            run_id = uuid.uuid4().hex
            event_meta = json.loads(event['meta'])
            reply_target = event_meta.get('reply_target', '')
            send_result_to_source = event_meta.get('send_result_to_source', True) is not False
            self.current_run = {"id": run_id, "event_id": event["id"], "started": time.time(), 'reply_target': reply_target, 'send_result_to_source': send_result_to_source}
            self.store.execute("INSERT INTO runs (id,event_id,started,status,trace,error) VALUES (?,?,?,'running','{}','')", (run_id, event["id"], time.time()))
            inv = Invocation(run_id, event["target"], event["actor"], instance=self.agents.get("main"))
            inv.metadata['_main_event_id'] = event['id']
            inv.metadata['script_chain'] = event_meta.get('script_chain', [])
            inv.metadata['wake_events'] = [copy.deepcopy(event)]
            self.store.execute("UPDATE events SET meta=json_set(meta,'$.wake_run_id',?) WHERE id=?", (run_id, event['id']))
            self.chat.event(self.store.one('SELECT * FROM events WHERE id=?', (event['id'],)))
            inv.send_result_to_source = send_result_to_source
            from .main_message_tools import install as install_message_tools
            install_message_tools(self, inv)
            inv.metadata['reply_target'] = reply_target
            self.store.log("info", "agent", "agent.started", run_id=run_id, data={"event_id": event["id"], "agent_id": "main"})
            started_at = self.current_run['started']
            status, error = 'failed', ''
            self.main_activity.begin(run_id, started_at)
            self._active_wake = event
            self.conversation.endpoint.bind(run_id, event_meta)
            try:
                await inv.instance.dispatch("started", {"run_id": run_id, "started_at": started_at, "invocation": inv})
                profile = self.prepare_agent(inv)
                persona = self.persona_chat_fields(profile)
                from .wake_routing import activate, begin_temporary, restore_temporary
                begin_temporary(self, event, inv)
                messages = self.failed_requests.restore(event, inv)
                if messages is None:
                    event = activate(self, event, inv)
                    inv.metadata['wake_events'][0] = copy.deepcopy(event)
                self.conversation.process("run.started", run_id=run_id, event_id=event["id"], agent_id="main",
                                          **persona)
                if messages is None:
                    messages = self.prompt(event, inv)
                    await self.collect_wake_context(inv)
                result, usage = await asyncio.wait_for(self.agent_loop(messages, inv), 600)
                if result.strip():
                    await self.deliver_reply(inv, result)
                from .main_context import complete
                complete(self, event, inv, messages, result)
                await inv.instance.dispatch("completed", {"run_id": run_id, "result": result, "usage": usage, "invocation": inv})
                for plugin in self.registry.plugins:
                    callback = getattr(plugin, 'observe_main_wake', None)
                    if callback and plugin.id in self.registry.visible_plugin_ids(inv):
                        try:
                            callback(event, inv, result)
                        except Exception as exc:
                            self.store.log('warning', plugin.id, 'memory.observe.failed', run_id=run_id, data={'error': type(exc).__name__})
                self.error = ""
                self.store.log("info", "agent", "agent.completed", run_id=run_id)
                self.conversation.process("run.completed", run_id=run_id, event_id=event["id"], agent_id="main")
                status = 'done'
            except BaseException as exc:
                interrupted = isinstance(exc, asyncio.CancelledError)
                status = 'interrupted' if interrupted else 'failed'
                error = "运行被中断，远端操作可能已执行" if interrupted else (
                    str(exc)[:500] if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__)
                for event_id in [event['id'], *inv.metadata.get('absorbed_events', [])]:
                    row = self.store.one('SELECT meta FROM events WHERE id=? AND status=\'running\'', (event_id,))
                    metadata = json.loads(row['meta']) if row else {}
                    # Messages absorbed but not submitted are still independent
                    # work. The primary wake was attempted and gets its own error.
                    if row and event_id != event['id'] and not metadata.get('wake_submitted'):
                        self.store.execute("UPDATE events SET status='pending',error='',meta=json_remove(meta,'$.absorbed_run_id','$.absorbed_at','$.wake_run_id') WHERE id=? AND status='running'", (event_id,))
                    else:
                        self.store.execute("UPDATE events SET status=?,error=? WHERE id=? AND status='running'", ('interrupted' if interrupted else 'failed', error, event_id))
                    self.chat.event(self.store.one('SELECT * FROM events WHERE id=?', (event_id,)))
                self.store.execute("UPDATE runs SET status=?,finished=?,error=? WHERE id=?",
                                   ("interrupted" if interrupted else "failed", time.time(), error, run_id))
                self.error = error
                self.store.log("warning" if interrupted else "error", "agent", "agent.interrupted" if interrupted else "agent.failed", run_id=run_id, data={"error": error})
                await inv.instance.dispatch("cancelled" if interrupted else "failed", {"run_id": run_id, "error": error, "invocation": inv})
                self.conversation.process("run.failed", run_id=run_id, event_id=event["id"], error=error, agent_id="main")
                if interrupted:
                    raise
            finally:
                finished_at = time.time()
                self.store.execute('UPDATE runs SET finished=? WHERE id=?', (finished_at, run_id))
                from .wake_routing import restore_temporary
                restore_temporary(self, inv)
                self._active_wake = None
                self.current_run = None
                self.main_activity.finish(run_id, status, finished_at)
                await self.conversation.endpoint.finish(run_id, status, [event['id'], *inv.metadata.get('absorbed_events', [])])
                await inv.instance.dispatch('finished', {
                    'run_id': run_id, 'started_at': started_at, 'finished_at': finished_at,
                    'status': status, 'error': error, 'invocation': inv,
                })

    def main_context_usage(self):
        return self.metrics.context_usage()

    UPDATE_CHECK_INTERVAL = 15 * 60

    def trigger_update_check(self):
        self._update_wake.set()

    async def update_check_loop(self):
        while True:
            try:
                await asyncio.wait_for(self._update_wake.wait(), timeout=self.UPDATE_CHECK_INTERVAL)
            except asyncio.TimeoutError:
                pass
            self._update_wake.clear()
            try:
                await self.check_updates()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.store.log('warning', 'updates', 'updates.check_failed', data={'error': type(exc).__name__})

    async def check_updates(self, *, force=False):
        async def check_plugins():
            try:
                snapshot = await self.marketplace.snapshot(refresh=force)
            except Exception as exc:
                state = self.marketplace.update_state()
                return {
                    'revision': state['revision'],
                    'checked_at': state['checked_at'],
                    'available': len(state['updates']),
                    'updates': state['updates'],
                    'error': str(exc)[:300] if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__,
                }
            state = self.marketplace.update_state()
            failed = [
                {'id': source.get('id', ''), 'name': source.get('name', ''), 'error': source.get('error', '')}
                for source in snapshot.get('sources', [])
                if source.get('status') in ('error', 'stale')
            ]
            return {
                'revision': state['revision'],
                'checked_at': state['checked_at'],
                'available': len(state['updates']),
                'updates': state['updates'],
                'failed_sources': failed,
            }

        system, plugins = await asyncio.gather(
            self.update_check.snapshot(force=force), check_plugins(), return_exceptions=True,
        )
        if isinstance(system, BaseException):
            system = {'current': '', 'latest': None, 'available': False, 'ignored_version': '',
                      'error': type(system).__name__}
        if isinstance(plugins, BaseException):
            market = getattr(self, 'marketplace', None)
            state = market.update_state() if market is not None else {
                'revision': 0, 'checked_at': 0.0, 'updates': {},
            }
            plugins = {
                'revision': state['revision'],
                'checked_at': state['checked_at'],
                'available': len(state['updates']),
                'updates': state['updates'],
                'error': type(plugins).__name__,
            }
        return {'system': system, 'plugins': plugins}

    def status(self):
        availability={plugin.id:self.registry.availability(plugin.id) for plugin in self.registry.plugins}
        schedule = self.config.settings.arrangement_schedule
        schedule_status = None if schedule is None else {
            "enabled": schedule.data["enabled"],
            "interval_minutes": schedule.data["interval_minutes"],
            "jitter_minutes": schedule.data["jitter_minutes"],
            "version": schedule.version,
        }
        marketplace = getattr(self, 'marketplace', None)
        updates_revision = marketplace.update_state()['revision'] if marketplace is not None else 0
        return {"enabled": self.config.settings.enabled, "configured": self.config.settings.ready(),
                "arrangement_schedule": schedule_status, "timezone": self.config.settings.timezone,
                "registry_revision": self.registry.revision, "agents_revision": self.agents.revision,
                "plugin_updates_revision": updates_revision,
                "main_session": "main",
                "main_context_usage": self.main_context_usage(),
                "main_activity": self.main_activity.snapshot(),
                "idle_compression": dict(self.idle_compression.record),
                "running": {key:value for key,value in self.current_run.items() if not key.startswith('_')} if self.current_run else None, "error": self.error,
                "agent_states": {key:{"busy":value.busy,"resetting":value.resetting} for key,value in self.agents.instances.items()},
                "plugin_states":availability,
                "queue": self.store.rows("SELECT status,count(*) AS count FROM events WHERE kind='wake' GROUP BY status"),
                "plugins": [{"name": plugin.id} for plugin in self.registry.plugins if not required(plugin.id)],
                "tools": [{"name": tool.name, "description": tool.description, "plugin_id": tool.plugin_id} for tool in self.registry.tools.values() if availability.get(tool.plugin_id,{}).get("available")]}

    def function_catalog(self, agent_id="main"):
        profile = self.agents.profile(agent_id)
        _, model = self.config.settings.selected_model(model_id=profile["effective_model_id"])
        invocation = Invocation("catalog", self.main_target(),
            agent_id=agent_id, persona_id=profile["effective_persona_id"], instance=self.agents.get(agent_id))
        return [{"name": tool.name, "plugin_id": tool.plugin_id, "source_label": self.registry.tool_sources.get(tool.plugin_id) or ("系统" if required(tool.plugin_id) else tool.plugin_id), "description": tool.description,
            "parameters": tool.parameters, "exposure": tool.exposure, "audience": tool.audience,
            "available": bool(model and model.capabilities.tools)}
            for tool in self.registry.available(invocation)]
