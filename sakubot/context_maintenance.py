"""Exclusive main-context maintenance, shared by manual and idle compression."""
import asyncio
import json
import time
import uuid

from .context_archive import working_summary
from .plugin import Invocation
from .prompt_policy import header_message
from .store import encode


def begin(runtime, *, trigger='manual'):
    if trigger not in ('manual', 'idle'):
        raise ValueError('压缩触发类型无效')
    instance = runtime.agents.get('main')
    if runtime.current_run or instance.busy or instance.resetting or runtime.control.quiescing():
        raise RuntimeError('主智能体正在运行，请稍后压缩')
    if runtime.main_activity.has_pending():
        raise RuntimeError('主对话有待处理消息，请稍后压缩')
    memo, history = runtime.main_history()
    if not history and not memo.get('text'):
        raise ValueError('没有可压缩的上下文')
    run_id = uuid.uuid4().hex
    inv = Invocation(run_id, 'main', instance=instance)
    # Maintenance remains visible in the console without messaging a conversation source.
    inv.send_result_to_source = False
    runtime.prepare_agent(inv)
    settings = inv.metadata['_model_settings']
    _, model = settings.selected_model(model_id=inv.model_id)
    if not model or not model.capabilities.text:
        raise ValueError('请先配置支持文本的主智能体模型')
    messages = [header_message(inv.metadata['_prompt_header'])]
    if memo.get('text'):
        messages.append(working_summary(memo['text']))
    messages.extend(history)
    tools = [tool.schema() for tool in runtime.registry.model_tools(inv)] if model.capabilities.tools else []
    if trigger == 'idle':
        window = model.effective_window() or settings.context_chars
        if not settings.compression_enabled or runtime.compression.tokens(messages, tools, inv.model_id) < window * settings.compression_idle_threshold:
            return {'status': 'skipped', 'reason': 'below_threshold'}
        plan = (runtime.compression.truncation_groups(messages, inv) if settings.compression_mode == 'truncate'
                else runtime.compression.plan(messages, inv, window, False))
        if not plan:
            return {'status': 'skipped', 'reason': 'no_complete_history'}
    # Anchor process records to existing chat; maintenance does not invent a wake.
    anchor = runtime.store.one("SELECT id FROM events WHERE id>? AND coalesce(json_extract(meta,'$.exclude_main'),0)=0 AND coalesce(json_extract(meta,'$.exclude_context'),0)=0 ORDER BY id DESC LIMIT 1", (runtime.chat.boundary()['cutoff'],))
    if not anchor:
        raise ValueError('没有可压缩的主对话')
    event_id = anchor['id']
    inv.metadata['_idle_revision'] = runtime.main_activity.snapshot()['revision']
    inv.metadata['_context_revision'] = runtime.chat.boundary()['revision']
    trace = {'manual_compression': trigger == 'manual', 'context_maintenance': True,
             'compression_trigger': trigger, 'agent_id': 'main', 'model_id': inv.model_id, 'compressions': []}
    started = time.time()
    runtime.store.execute("INSERT INTO runs (id,event_id,started,status,trace,error) VALUES (?,?,?,'running',?,'')", (run_id, event_id, started, encode(trace)))
    profile = inv.metadata.get('agent_profile')
    persona = runtime.persona_chat_fields(profile) if callable(getattr(runtime, 'persona_chat_fields', None)) else {}
    runtime.current_run = {'id': run_id, 'event_id': event_id, 'started': started,
                           'kind': 'compression', 'compression_trigger': trigger,
                           'send_result_to_source': inv.send_result_to_source,
                           **persona}
    job = asyncio.create_task(execute(runtime, messages, inv, tools, trigger))
    runtime.compression.manual_job = job
    runtime.jobs.append(job)

    def finished(task):
        # Cancellation before the first instruction cannot execute a finally block.
        if runtime.current_run and runtime.current_run['id'] == run_id:
            settle(runtime, inv, trigger, 'interrupted' if task.cancelled() else 'failed', '压缩作业未完成')
        if task in runtime.jobs:
            runtime.jobs.remove(task)
        if runtime.compression.manual_job is task:
            runtime.compression.manual_job = None
        if not task.cancelled():
            task.exception()

    job.add_done_callback(finished)
    return {'run_id': run_id, 'status': 'running'}


def idle_can_commit(runtime, inv):
    activity = runtime.main_activity.snapshot()
    return (not activity['active_run_id'] and activity['revision'] == inv.metadata['_idle_revision']
            and runtime.chat.boundary()['revision'] == inv.metadata['_context_revision']
            and runtime.config.settings.ready() and runtime.config.settings.compression_enabled
            and not runtime.control.quiescing() and not runtime.main_activity.has_pending())


def settle(runtime, inv, trigger, status, error, outcome=None):
    runtime.store.execute('UPDATE runs SET status=?,finished=?,error=? WHERE id=?',
                           (status, time.time(), error, inv.run_id))
    runtime.live.publish('run.completed' if status == 'done' else 'run.failed',
                         run_id=inv.run_id, agent_id='main', error=error)
    if runtime.current_run and runtime.current_run['id'] == inv.run_id:
        runtime.current_run = None
    if trigger == 'idle':
        runtime.idle_compression.completed(outcome or status)
    runtime.main_activity.changed.set()
    runtime.changed.set()


async def execute(runtime, messages, inv, tools, trigger):
    status, error = 'done', ''
    outcome = None
    runtime.live.publish('run.started', run_id=inv.run_id,
                         event_id=runtime.current_run['event_id'], agent_id='main',
                         **{key: runtime.current_run.get(key, '') for key in
                            ('persona_id', 'persona_name', 'persona_avatar')})
    try:
        async with inv.instance.lock:
            guard = (lambda: idle_can_commit(runtime, inv)) if trigger == 'idle' else None
            if guard and not guard():
                raise asyncio.CancelledError()
            result = await runtime.compression.compact(messages, inv, tools, force=trigger == 'manual',
                                                       trigger=trigger, commit_check=guard)
            outcome = (result or {}).get('status')
            row = runtime.store.one('SELECT trace FROM runs WHERE id=?', (inv.run_id,))
            trace = json.loads(row['trace'])
            trace['context_after'] = runtime.compression.tokens(messages, tools, inv.model_id)
            trace['maintenance_result'] = result
            runtime.store.execute('UPDATE runs SET trace=? WHERE id=?', (encode(trace), inv.run_id))
    except BaseException as exc:
        status = 'interrupted' if isinstance(exc, asyncio.CancelledError) else 'failed'
        error = str(exc)[:500] if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
        runtime.store.log('info' if status == 'interrupted' else 'error', 'agents',
                          'context.' + trigger + '_compression.' + status,
                          run_id=inv.run_id, data={'error': error})
    finally:
        settle(runtime, inv, trigger, status, error, outcome)
        if runtime.compression.manual_job is asyncio.current_task():
            runtime.compression.manual_job = None
