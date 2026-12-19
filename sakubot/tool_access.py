"""Shared tool audiences and framework-established execution provenance."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .components import builtin


@dataclass(frozen=True)
class CallFrame:
    policy: object
    invocation: object
    model: bool
    blocked: bool


_CALL_FRAME = ContextVar('sakubot_tool_call_frame', default=None)


class ToolAccess:
    def __init__(self, runtime):
        self.runtime = runtime
        self.fork_epoch = 0

    def settings_changed(self, previous, current):
        if previous.main_fork_tools_enabled and not current.main_fork_tools_enabled:
            self.fork_epoch += 1

    def running(self, invocation):
        if invocation.agent_id == 'main':
            return (self.runtime.current_run or {}).get('id') == invocation.run_id
        return invocation.instance is not None and invocation.instance.active_wake == invocation.run_id

    def enabled(self, invocation):
        instance = invocation.instance
        if instance:
            instance.ensure_active()
            if not instance.tools_enabled:
                return False
            if instance.fork_source and not self.runtime.agents.get(instance.fork_source).tools_enabled:
                return False
        settings = invocation.metadata.get('_model_settings') if invocation.origin == 'agent' else None
        if settings is not None:
            _, model = settings.selected_model(model_id=invocation.model_id)
            if not model or not model.capabilities.tools:
                return False
        return True

    def main_identity(self, invocation):
        if invocation is None or invocation.origin != 'agent':
            return False
        agents, instance = self.runtime.agents, invocation.instance
        if (instance is None or agents.instances.get(invocation.agent_id) is not instance
                or not instance.active or not instance.tools_enabled):
            return False
        if invocation.agent_id == 'main':
            return True
        declaration = agents.declarations.get(invocation.agent_id, {})
        if not declaration.get('ephemeral') or declaration.get('source') != 'main':
            return False
        if not agents.get('main').tools_enabled:
            return False
        settings = self.runtime.config.settings
        initial = invocation.metadata.get('_model_settings', settings)
        return (settings.main_fork_tools_enabled and initial.main_fork_tools_enabled
                and invocation.metadata.get('_main_tools_epoch', self.fork_epoch) == self.fork_epoch)

    def allowed(self, invocation, audience, *, execute=False):
        if audience != 'main':
            return True
        frame = _CALL_FRAME.get()
        # Administrative documentation can inspect declarations without a caller.
        if invocation is None:
            return not execute and not (frame and frame.policy is self and frame.blocked)
        if not self.main_identity(invocation):
            return False
        matching = frame is not None and frame.policy is self and frame.invocation is invocation
        if matching and frame.blocked:
            return False
        return not execute or bool(matching and frame.model and self.running(invocation))

    def require_main(self, invocation):
        if not self.allowed(invocation, 'main', execute=True):
            raise ValueError('该功能仅供主智能体或已获允许的主智能体副本直接调用，插件和脚本不能调用')

    @contextmanager
    def model_call(self, invocation):
        instance = invocation.instance
        valid = (invocation.origin == 'agent' and instance is not None and instance.active
                 and self.runtime.agents.instances.get(invocation.agent_id) is instance
                 and self.running(invocation) and bool(invocation.metadata.get('function_snapshots')))
        token = _CALL_FRAME.set(CallFrame(self, invocation, bool(valid), False))
        try:
            yield
        finally:
            _CALL_FRAME.reset(token)

    @contextmanager
    def handler(self, invocation, owner='', *, program=False):
        parent = _CALL_FRAME.get()
        matching = parent is not None and parent.policy is self and parent.invocation is invocation
        trusted = builtin(owner) or owner == 'mcp'
        blocked = program or not trusted or bool(matching and parent.blocked)
        token = _CALL_FRAME.set(CallFrame(self, invocation, bool(matching and parent.model), blocked))
        try:
            yield
        finally:
            _CALL_FRAME.reset(token)
