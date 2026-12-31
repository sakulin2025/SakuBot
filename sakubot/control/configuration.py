"""Validated incremental settings changes; running wakes keep their model snapshot."""
import asyncio

from pydantic import ValidationError
from ..config import Settings


MANAGED_SETTINGS = {'memory', 'web_search', 'conversation_source_trust', 'conversation_source_tool_events', 'conversation_source_fallback', 'arrangement_schedule'}


class Configuration:
    def __init__(self, control):
        self.control, self.runtime = control, control.runtime

    async def apply(self, draft):
        if not isinstance(draft, dict):
            raise ValueError('配置须为对象')
        async with self.control.lock:
            return await self._apply(draft)

    async def _apply(self, draft):
        previous = self.runtime.config.settings
        draft = {'timezone': previous.timezone, **draft, **{name: getattr(previous, name) for name in MANAGED_SETTINGS}}
        providers=draft.get('providers', [])
        if not isinstance(providers,list) or any(not isinstance(row,dict) for row in providers):
            raise ValueError('供应商配置须为对象列表')
        for provider in providers:
            old = next((row for row in previous.providers if row.id == provider.get('id')), None)
            if old and not provider.get('api_key'):
                provider['api_key'] = old.api_key
        try:
            settings = Settings.model_validate(draft)
        except ValidationError:
            raise ValueError('配置字段、类型或引用无效') from None
        model_catalog = self.runtime.config
        if any(model.id in model_catalog.managed_owners or model.id.startswith('managed-') for model in settings.models):
            raise ValueError('插件管理的模型由所属插件修改')
        provider_ids = {provider.id for provider in settings.providers}
        if any(model.provider_id not in provider_ids for model in model_catalog.managed_models.values()):
            raise ValueError('供应商仍被插件管控的模型使用，请先调整插件设置')
        if settings.tts_model_id != previous.tts_model_id:
            raise ValueError('请通过音色管理修改主音色')
        self.runtime.personas.get(settings.main_persona_id)
        before, after = set(previous.plugins), set(settings.plugins)
        enabling, disabling = sorted(after - before), sorted(before - after)
        loaded_before = {name: self.runtime.registry.loaded(name) for name in enabling + disabling}
        try:
            for name in disabling:
                await self.control.plugins.idle(name)
            self.runtime.config.save(settings)
            self.runtime.model.settings = settings
            for name in enabling:
                await self.runtime.registry.enable(name, start=self.runtime.sources_started)
            for name in disabling:
                await self.runtime.registry.disable(name)
        except BaseException as exc:
            self.runtime.config.save(previous)
            self.runtime.model.settings = previous
            failed = []
            for name, was_loaded in loaded_before.items():
                if self.runtime.registry.loaded(name) == was_loaded:
                    continue
                try:
                    if was_loaded:
                        await self.runtime.registry.enable(name, start=self.runtime.sources_started)
                    else:
                        await self.runtime.registry.disable(name)
                except Exception as rollback_error:
                    failed.append(name)
                    self.runtime.store.log('error', name, 'config.rollback.failed',
                                           data={'error': type(rollback_error).__name__})
            if failed and not isinstance(exc, asyncio.CancelledError):
                raise RuntimeError('配置已恢复，但插件运行状态未完全恢复：' + '、'.join(failed)) from None
            if isinstance(exc,(asyncio.CancelledError,ValueError,RuntimeError)):
                raise
            raise ValueError('插件配置未能应用（'+type(exc).__name__+'），已恢复原配置') from None
        if settings.conversation.endpoint_enabled != previous.conversation.endpoint_enabled:
            self.runtime.conversation.endpoint.configure(settings.conversation.endpoint_enabled)
        self.runtime.tool_access.settings_changed(previous, settings)
        self.runtime.agents.changed()
        self.runtime.idle_compression.wake_arrived()
        if not self.runtime.current_run:
            await self.runtime.sync_main_worker()
        self.runtime.live.publish('conversation.settings', **settings.conversation.model_dump())
        self.runtime.store.log('info', 'control', 'config.applied', data={'fields': [key for key in Settings.model_fields if getattr(settings,key) != getattr(previous,key)]})
        return {'ok': True, 'config': self.runtime.config.public()}

    async def patch(self, values):
        if not isinstance(values, dict) or set(values) - (set(Settings.model_fields) - MANAGED_SETTINGS):
            raise ValueError('配置字段无效')
        # A full snapshot is created at execution time, not when an operation is queued.
        async with self.control.lock:
            return await self._apply({**self.runtime.config.settings.model_dump(), **values})

    def save_managed(self, **values):
        # The owning service validates the change and holds the configuration lock.
        if set(values) - MANAGED_SETTINGS:
            raise ValueError('配置字段无效')
        config = self.runtime.config
        settings = config.settings.model_copy(update=values)
        config.save(settings, require_ready=False)
        self.runtime.model.settings = settings

    async def maintain(self):
        runtime = self.runtime
        if not any(runtime.agent_jobs.values()):
            configured = runtime.config.settings.agent_concurrency
            if configured != self.control.agent_concurrency:
                runtime.agent_slots = asyncio.Semaphore(configured)
                self.control.agent_concurrency = configured
        if not runtime.current_run and not runtime.config.settings.ready() and runtime.main_job:
            await runtime.sync_main_worker()
