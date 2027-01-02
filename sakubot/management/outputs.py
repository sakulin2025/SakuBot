"""Versioned response projections. Preserve additive fields from runtime and plugins."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, create_model

from ..config import (Capabilities, ConversationSettings, ModelMetadata, ProgressReminderSettings,
                      RequestRetrySettings, SpeechConfig)


class Output(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True)


def record(title, /, **fields):
    """Compact declaration for records whose fields are all required."""
    return create_model(title, __base__=Output, **{k: (v, ...) for k, v in fields.items()})


class Version(BaseModel):
    version: str
    api_version: int
    supported_api_versions: list[int]
    plugin_ui_version: int
    capabilities: list[str]


class Error(BaseModel):
    code: str
    detail: str
    request_id: str
    fields: list[str] | None = None


class AgentInfo(Output):
    id: str
    local_id: str
    plugin_id: str
    name: str
    description: str
    persona_id: str
    model_id: str
    persona_mode: Literal['default', 'library', 'managed', 'fork']
    plugin_persona_id: str
    plugin_model_id: str
    effective_persona_id: str
    effective_model_id: str
    persona_source: str
    model_source: str
    persona_name: str
    model_name: str
    busy: bool
    resetting: bool
    ready: bool
    enabled: bool
    source: str = ''
    ephemeral: bool = False
    visible: bool = False


class Message(Output):
    id: int
    uid: str
    at: float
    source: str
    actor: str
    label: str
    target: str
    text: str
    status: str
    kind: str
    role: Literal['assistant', 'user', 'event']
    meta: dict
    wake_stage: str
    client_id: str = ''


class Running(Output):
    id: str
    event_id: int
    started: float
    kind: str = ''
    persona_id: str = ''
    persona_name: str = ''
    persona_avatar: str = ''


class ProcessEntry(Output):
    key: str
    kind: Literal['tool', 'model', 'compression']
    at: float
    status: str
    finished: float | None = None
    step: int = 0
    name: str = ''
    plugin_id: str = ''
    display: dict[str, str] = {}
    arguments: Any = None
    output: Any = None
    error: str = ''


ModelStep = record('ModelStep', request_id=str, run_id=str, step=int, content=str, status=str)
ProcessRun = record('ProcessRun', id=str, event_id=int, status=str, entries=list[ProcessEntry])


class ChatSnapshot(Output):
    context_revision: int
    context_cutoff: int
    messages: list[Message]
    before: int | None
    has_more: bool
    live: list[ModelStep]
    tools: list[dict]
    processes: list[ProcessRun]
    activity: list[dict]
    running: Running | None
    enabled: bool
    sequence: int


class Source(Output):
    id: str
    plugin_id: str
    name: str
    trusted: bool
    tool_events: bool
    last_used_at: float | None
    fallback: bool
    builtin: bool
    capabilities: list[str]
    available: bool
    reason: str
    connection_state: str = ''


AgentState = record('AgentState', busy=bool, resetting=bool)
PluginState = record('PluginState', available=bool, state=Literal['disabled', 'unavailable', 'pending_configuration', 'enabled'], reason=str)
Frequency = record('Frequency', enabled=bool, interval_minutes=float, jitter_minutes=float, version=int)
ContextUsage = record('ContextUsage', percent=float, estimated=bool)
QueueCount = record('QueueCount', status=str, count=int)
ToolInfo = record('ToolInfo', name=str, description=str, plugin_id=str)


class FunctionInfo(ToolInfo):
    source_label: str
    exposure: Literal['core', 'deferred', 'internal']
    audience: Literal['main', 'all']
    parameters: dict
    available: bool


class Status(Output):
    version: str
    runtime_version: int
    min_runtime_version: int
    enabled: bool
    configured: bool
    agents_revision: str
    registry_revision: str
    plugin_updates_revision: int
    main_session: str
    timezone: str
    main_context_usage: ContextUsage | None
    main_activity: dict
    idle_compression: dict
    arrangement_schedule: Frequency | None
    running: Running | None
    error: str
    agent_states: dict[str, AgentState]
    plugin_states: dict[str, PluginState]
    queue: list[QueueCount]
    plugins: list[record('LoadedPlugin', name=str)]
    tools: list[ToolInfo]


class Persona(Output):
    created: float
    updated: float
    id: str
    name: str
    prompt: str
    avatar: str
    visible_plugins: list[str] | None
    retry_notice: str
    failure_notice: str
    compression_notice: str


class State(Output):
    id: str
    owner: str
    name: str
    type: str
    origin: str
    value: Any
    status: str
    version: int


class PublicProvider(BaseModel):
    # Never serialize a provider credential, even if the service adds it by mistake.
    id: str
    name: str
    enabled: bool
    api_base: str
    api_key_configured: bool


def public_fields(model):
    # These nested settings are fully materialized by Config.public(). Reuse
    # field types without running input migrations or exposing write defaults.
    return record('Public' + model.__name__, **{key: field.annotation for key, field in model.model_fields.items()})


PublicCapabilities = public_fields(Capabilities)
PublicMetadata = public_fields(ModelMetadata)
PublicSpeech = public_fields(SpeechConfig)
PublicConversation = public_fields(ConversationSettings)
PublicReminder = public_fields(ProgressReminderSettings)
PublicRetry = public_fields(RequestRetrySettings)
AgentDefaults = record('AgentDefaults', persona_id=str, model_id=str)


class PublicModel(Output):
    id: str
    name: str
    provider_id: str
    model_id: str
    enabled: bool
    capabilities: PublicCapabilities
    extra_body: dict
    context_window: int
    effective_context_window: int
    embedding_dimensions: int
    speech: PublicSpeech | None
    managed_by: str = ''
    metadata: PublicMetadata


class ModelCatalog(Output):
    providers: list[PublicProvider]
    models: list[PublicModel]
    main_model_id: str
    lightweight_model_id: str


class Configuration(ModelCatalog):
    enabled: bool
    timezone: str
    conversation: PublicConversation
    main_persona_id: str
    tts_model_id: str
    max_steps: int
    unlimited_steps: bool
    wake_prompt_template: str
    progress_reminder: PublicReminder
    request_retry: PublicRetry
    compression_enabled: bool
    compression_mode: Literal['llm_summary', 'truncate']
    compression_threshold: float
    compression_idle_threshold: float
    compression_idle_min_minutes: float
    compression_idle_max_minutes: float
    context_chars: int
    plugins: list[str]
    agent_concurrency: int
    main_fork_tools_enabled: bool
    main_session: dict[str, str]
    agent_settings: dict[str, AgentDefaults]
    memory: dict
    web_search: dict


class Operation(Output):
    id: str
    action: str
    status: str
    created: float
    updated: float


class Receipt(Output):
    operation_id: str
    status: str = 'queued'
    execution: str = 'queued'


class Run(Output):
    id: str
    status: str
    event_id: int | None
    started: float
    finished: float | None


class SkillSummary(Output):
    id: str
    name: str
    description: str
    plugin_id: str
    source: str
    version: str


class SkillDetail(SkillSummary):
    content: str
    body: str
    functions: dict
    files: list[str]


class SkillFile(Output):
    id: str
    path: str
    content: str
    binary: bool
    has_more: bool
    offset: int = 0
    next_offset: int = 0
    total_lines: int = 0


class RouteInfo(BaseModel):
    owner: str
    path: str
    methods: list[str]


class RouteCatalog(BaseModel):
    revision: str
    items: list[RouteInfo]


class Upload(Output):
    size: int
    offset: int = 0
    path: str = ''


Ok = record('Ok', ok=bool)
Identifier = record('Identifier', id=str)
Deleted = record('Deleted', deleted=str)
Items = record('Items', items=list[dict])
Page = record('Page', items=list[dict], next_before=int | None)
Agents = record('Agents', revision=str, defaults=AgentDefaults, items=list[AgentInfo])
Saved = record('Saved', ok=bool, config=Configuration)
Sources = record('Sources', current=str, items=list[Source])
Sent = record('Sent', message=Message, duplicate=bool)
Registry = record('Registry', revision=str, pages=list[dict], plugins=list[dict], page_groups=list[dict])
PluginSettings = record('PluginSettings', fields=list[dict], values=dict, required_any=list, requires_connection=bool)
Market = record('Market', sakubot_version=str, sources=list[dict], items=list[dict], settings=dict, tags=list, categories=list)
Update = record('Update', current=str, available=bool, latest=dict | None)
AvailableModels = record('AvailableModels', items=list[dict], fetched_at=float)
Voice = record('Voice', id=str, voice_id=str, model_id=str)
SkillSettings = record('SkillSettings', model_id=str, effective_model_id=str, ready=bool,
                       models=list[record('EmbeddingModel', id=str, name=str)])
SkillIssue = record('SkillIssue', id=str, error=str, retryable=bool)
VoiceInfo = record('VoiceInfo', id=str, model_id=str, voice_id=str, name=str, managed_by=str,
                   is_main=bool, available=bool, reason=str)
Mcp = record('Mcp', revision=str, title=str, data=dict, sections=list)
BaseUrl = record('BaseUrl', base_url=str)
EndpointResult = Items | Identifier | Deleted

RESPONSES = {
    'GET timezones': list[str], 'GET status': Status,
    'GET config': Configuration, 'PUT config': Saved, 'PATCH config': Saved, 'PATCH admin-token': Ok,
    'GET setup': record('Setup', completed=dict[str, bool], optional=list, steps=list, plugins=list[dict]),
    'GET agents': Agents, 'PATCH agent-defaults': Agents, 'PATCH agents/{identifier}': Agents,
    'PATCH agents/main/state': Agents, 'POST agents/{identifier}/clear-context': Agents,
    'POST agents/{identifier}/reset': Agents,
    'GET personas': list[Persona], 'GET personas/{identifier}': Persona,
    'POST personas': Persona, 'DELETE personas/{identifier}': Ok,
    'GET events': Page, 'GET wake-log': record('WakePage', items=list[dict], next_before=str | None), 'GET logs': Page, 'GET tool-calls': Page,
    'POST events': record('EventReceipt', id=int, uid=str, kind=str),
    'POST events/{identifier}/cancel': record('Cancelled', cancelled=bool, status=str),
    'GET runs': list[Run], 'GET runs/{identifier}': Run,
    'GET runs/{identifier}/wake-detail': record('WakeDetail', id=str, status=str, request_state=str, messages=list, injections=list),
    'GET deliveries': list[record('Delivery', id=str, target=str, text=str, action=str, params=str,
                                  status=str, result=str, error=str, at=float)],
    'GET chat': ChatSnapshot, 'POST chat': Sent, 'POST chat/retry': Sent, 'POST chat/rollback': ChatSnapshot,
    'POST chat/clear-context': Ok, 'POST chat/compress-context': record('Compression', status=str),
    'POST chat/stop': record('Stopped', run_id=str, stopped=bool),
    'GET conversation-sources': Sources, 'PUT conversation-sources/current': Sources,
    'PUT conversation-sources/fallback': Sources, 'PUT conversation-sources/trust': Sources,
    'PUT conversation-sources/tool-events': Sources,
    'GET wake-prompt': record('Prompt', default=str, variables=list[dict]),
    'POST wake-prompt/preview': record('PreviewText', text=str),
    'GET model-catalog': ModelCatalog, 'POST models': Identifier, 'POST providers': Identifier,
    'DELETE providers/{identifier}': Saved, 'DELETE models/{identifier}': Saved,
    'GET providers/{identifier}/models': AvailableModels, 'POST providers/{identifier}/models/fetch': AvailableModels,
    'POST models/import': record('Imported', added=list[str]),
    'GET models/speech/status': record('SpeechStatus', items=dict),
    'POST models/speech/test': record('SpeechAudio', elapsed_ms=int, audio_base64=str, mime=str) | record('SpeechText', elapsed_ms=int, text=str),
    'GET speech/voices': record('Voices', items=list[VoiceInfo], main_voice_id=str),
    'PUT speech/main-voice': record('MainVoice', main_voice_id=str),
    'POST speech/voices': Voice, 'PUT speech/voices/{identifier}': Voice,
    'DELETE speech/voices/{identifier}': record('DeletedVoice', deleted=bool),
    'GET tool-groups': record('ToolGroups', items=list[dict], total=int, has_more=bool),
    'GET functions': record('Functions', items=list[FunctionInfo], model_id=str, tool_loading=Literal['eager', 'deferred'], registry_revision=str),
    'GET skills/settings': SkillSettings, 'PATCH skills/settings': SkillSettings,
    'GET skills': record('Skills', items=list[SkillSummary], errors=list[SkillIssue]), 'GET skills/runs': Items, 'GET skills/runs/{run_id}': Identifier,
    'GET skills/{identifier}': SkillDetail,
    'GET skills/{identifier}/file': SkillFile,
    'GET plugin-registry': Registry, 'PATCH plugins/{identifier}': Registry,
    'POST plugins/{identifier}/reload': Registry, 'DELETE plugins/{identifier}': Registry,
    'GET plugins/{identifier}/settings': PluginSettings, 'PUT plugins/{identifier}/settings': PluginSettings,
    'GET plugins/{identifier}/development': record('Development', marketplace=dict | None),
    'GET plugins/{identifier}/marketplace-candidates': list[dict],
    'POST plugins/{identifier}/development/{action}': Receipt | record('DevelopmentResult', name=str, source=dict),
    'POST plugin-packages/import': record('PackageImport', name=str, enabled=bool),
    'GET plugin-marketplace': Market, 'POST plugin-marketplace/refresh': Market,
    'PUT plugin-marketplace/settings': Market, 'POST plugin-marketplace/install': Receipt,
    'GET update-check': Update, 'POST update-check/ignore': Update,
    'POST update-check/run': record('Updates', system=Update, plugins=dict),
    'GET system-control': record('Control', restart_supported=bool, version=str, boot_id=str, operations=list[Operation], config=Configuration),
    'GET planning/overview': record('Planning', timezone=str, status=str, items=list[dict], arrangements=list[dict]),
    'GET system-operations': list[Operation], 'GET system-operations/{identifier}': Operation,
    'DELETE system-operations/{identifier}': Operation, 'POST system-operations': Receipt,
    'GET system-tasks': list[Operation], 'POST system-tasks/read': Ok, 'POST system-tasks/{identifier}/retry': Receipt,
    'GET system-states': record('States', items=list[State]), 'POST system-states': State,
    'PUT system-states/{identifier}': State, 'PATCH system-states/{identifier}': State,
    'DELETE system-states/{identifier}': Deleted,
    'GET service-endpoints': record('Endpoints', settings=BaseUrl, items=list[dict], states=list[State]),
    'POST service-endpoints/actions': EndpointResult, 'PUT service-endpoints/settings': BaseUrl,
    'GET service-endpoints/openapi.json': dict,
    'GET mcp': Mcp, 'POST mcp/actions': record('McpResult', result=type(None), state=Mcp),
    'POST conversation/uploads': Upload, 'GET conversation/uploads/{key}': Upload,
}
