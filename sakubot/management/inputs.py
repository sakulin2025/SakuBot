"""Wire inputs for management API v1. Business invariants remain in the services."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..config import ModelConfig, ProviderConfig, Settings


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Toggle(Input):
    enabled: bool


class Preferences(Input):
    persona_id: str = ''
    model_id: str = ''


class Token(Input):
    token: str = Field(min_length=1, max_length=256, pattern=r'^[!-~]+$', json_schema_extra={'writeOnly': True})


class ConfigPatch(Input):
    section: Literal['model', 'runtime', 'conversation', 'settings']
    values: dict[str, Any]


class TailField(Input):
    key: str
    label: str
    value: str | None = None
    identity: str = ''


class TailCategory(Input):
    name: str
    fields: list[TailField]
    source: str = ''


class Event(Input):
    kind: Literal['context', 'wake', 'notify'] = 'context'
    text: str = Field('', max_length=200000)
    include_context: bool = False
    send_result_to_source: bool = True
    temporary_context: str = Field('', max_length=200000)
    wake_details: str | None = Field(None, max_length=30000)
    message_tail: list[TailCategory] | None = None


class ChatSend(Input):
    text: str = Field(min_length=1, max_length=100000)
    client_id: str = Field(min_length=1, max_length=100)


class Stop(Input):
    run_id: str


class Retry(Input):
    event_id: int


class Rollback(Retry):
    revision: int
    confirmation: Literal['回退']


class Clear(Input):
    confirmation: Literal['清除']


class Compress(Input):
    confirmation: Literal['压缩']


class Trust(Input):
    source_id: str
    trusted: bool


class ToolEvents(Input):
    source_id: str
    tool_events: bool


class Fallback(Input):
    source_id: str
    fallback: bool


class SelectSource(Input):
    id: str = ''


class PersonaWrite(Input):
    id: str = ''
    name: str
    prompt: str
    visible_plugins: list[str] | None = None
    avatar: str = ''
    retry_notice: str = ''
    failure_notice: str = ''
    compression_notice: str = ''


class OperationSubmit(Input):
    action: str
    payload: dict = Field(default_factory=dict)


class IgnoreUpdate(Input):
    version: str


class MarketRefresh(Input):
    source_id: str = ''


class MarketInstall(Input):
    source_id: str
    package_id: str
    enable: bool = False
    use_mirror: bool = False


class MarketSettings(Input):
    sources: list[dict] | None = None
    raw_mirror: str = ''
    git_mirror: str = ''
    github_token: str = Field('', json_schema_extra={'writeOnly': True})
    clear_github_token: bool = False


class ImportModels(Input):
    provider_id: str
    model_ids: list[str] = Field(max_length=1000)


class SpeechTest(Input):
    kind: Literal['tts', 'asr']
    model_id: str | None = None
    model: ModelConfig | None = None
    text: str = ''
    audio_base64: str = ''
    filename: str = ''


class ModelChoice(Input):
    model_id: str


class VoiceChoice(Input):
    voice_id: str


class VoiceWrite(VoiceChoice):
    model_id: str


class Preview(Input):
    kind: Literal['environment', 'source_change', 'source_risk'] = 'environment'
    template: str


class StateWrite(Input):
    name: str = ''
    type: Literal['string', 'number', 'boolean', 'json'] = 'string'
    values: dict = Field(default_factory=dict)
    minimum: float | None = None
    maximum: float | None = None
    description: str = ''
    value: Any = None
    expected_version: int | None = None


class StateUpdate(Input):
    value: Any
    expected_version: int | None = None


class EndpointSettings(Input):
    base_url: str


class Action(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True)
    action: str


class EndpointAction(Input):
    action: Literal['list', 'get', 'create', 'update', 'delete'] = 'list'
    id: str = ''
    values: dict = Field(default_factory=dict)


class McpAction(Action):
    revision: str
    section: str


# Operations with native FastAPI body parameters (Question, task IDs and
# development commands) already carry their schemas on the handler.
BODIES = {
    'PATCH admin-token': Token, 'PUT config': Settings, 'PATCH config': ConfigPatch,
    'POST events': Event, 'POST chat': ChatSend, 'POST chat/stop': Stop,
    'POST chat/retry': Retry, 'POST chat/rollback': Rollback,
    'POST chat/clear-context': Clear, 'POST chat/compress-context': Compress,
    'PUT conversation-sources/trust': Trust, 'PUT conversation-sources/tool-events': ToolEvents,
    'PUT conversation-sources/fallback': Fallback, 'PUT conversation-sources/current': SelectSource,
    'POST personas': PersonaWrite, 'PATCH agent-defaults': Preferences,
    'PATCH agents/{identifier}': Preferences, 'PATCH agents/main/state': Toggle,
    'POST system-operations': OperationSubmit, 'PATCH plugins/{identifier}': Toggle,
    'PUT plugins/{identifier}/settings': dict[str, Any], 'POST update-check/ignore': IgnoreUpdate,
    'POST plugin-marketplace/refresh': MarketRefresh | None,
    'PUT plugin-marketplace/settings': MarketSettings, 'POST plugin-marketplace/install': MarketInstall,
    'POST providers': ProviderConfig, 'POST models': ModelConfig, 'POST models/import': ImportModels,
    'POST models/speech/test': SpeechTest, 'PUT speech/main-voice': VoiceChoice,
    'POST speech/voices': VoiceWrite, 'PUT speech/voices/{identifier}': VoiceWrite,
    'PATCH skills/settings': ModelChoice, 'POST wake-prompt/preview': Preview,
    'POST system-states': StateWrite, 'PUT system-states/{identifier}': StateWrite,
    'PATCH system-states/{identifier}': StateUpdate, 'POST service-endpoints/actions': EndpointAction,
    'PUT service-endpoints/settings': EndpointSettings, 'POST mcp/actions': McpAction,
}
