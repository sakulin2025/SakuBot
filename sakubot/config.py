import json
import os
import re
import secrets
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from .local_time import detect_zone, set_zone, validate_zone
from .wake_prompt import DEFAULT as DEFAULT_WAKE_PROMPT, CHANGE_DEFAULT, RISK_DEFAULT, LEGACY_CHANGE_DEFAULT, validate_template, validate_change_template


def http_url(value):
    url = urlsplit(value)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("API 地址不正确")
    return value.rstrip("/")


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12], pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=100)
    api_base: str
    api_key: str = ""
    enabled: bool = True

    @field_validator("api_base")
    @classmethod
    def base(cls, value):
        return http_url(value)


class Capabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: bool = True
    image: bool = False
    audio: bool = False
    tools: bool = True
    embedding: bool = False
    tts: bool = False
    asr: bool = False


class SpeechConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api: str = "openai"
    voice: str = Field("", max_length=100)
    format: Literal["wav", "mp3"] = "wav"
    instruction: str = Field("", max_length=2000)
    language: str = Field("auto", max_length=8)

    @field_validator("language")
    @classmethod
    def validate_language(cls, value):
        value = value.strip().lower()
        if value != "auto" and not re.fullmatch(r"[a-z]{2}", value):
            raise ValueError("转写语言须为 auto 或两位 ISO 语言代码")
        return value


class ModelMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context_window: int = Field(0, ge=0, le=100000000)
    capabilities: dict[str, bool] = Field(default_factory=dict)
    source: str = ""
    fetched_at: float = 0


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12], pattern=r"^[A-Za-z0-9_-]{1,64}$")
    provider_id: str
    model_id: str = Field(min_length=1, max_length=300)
    name: str = Field(default="", max_length=100)
    enabled: bool = True
    capabilities: Capabilities = Field(default_factory=Capabilities)
    speech: SpeechConfig | None = None
    extra_body: dict = Field(default_factory=dict)
    context_window: int = Field(0, ge=0, le=100000000)
    embedding_dimensions: int = Field(0, ge=0, le=65536)
    metadata: ModelMetadata = Field(default_factory=ModelMetadata)

    @field_validator("extra_body")
    @classmethod
    def body(cls, value):
        if set(value) & {"model", "messages", "stream", "tools"}:
            raise ValueError("请求参数不能覆盖 model、messages、stream 或 tools")
        serialized = json.dumps(value, allow_nan=False)
        if len(serialized) > 30000:
            raise ValueError("请求参数过大")
        for key in ("max_tokens", "max_completion_tokens"):
            if key in value and (type(value[key]) is not int or value[key] < 1):
                raise ValueError("输出 Token 数必须为正整数")
        if "max_tokens" in value and "max_completion_tokens" in value:
            raise ValueError("不能同时设置两种输出 Token 参数")
        return value

    def effective_window(self):
        return self.context_window or self.metadata.context_window


class ConversationSettings(BaseModel):
    endpoint_enabled: bool = False
    model_config = ConfigDict(extra="forbid")
    mode: Literal['intelligent'] = 'intelligent'
    targets: list[str] = Field(default_factory=list, max_length=100)
    ignore_parenthesized_messages: bool = False
    ignore_similar_messages: bool = False
    similar_message_threshold: int = Field(80, ge=1, le=100)
    similar_message_window_seconds: int = Field(60, ge=1, le=86400)
    wake_insertion: Literal['queue', 'next_boundary', 'same_source_boundary'] = 'queue'
    same_source_priority: bool = False
    untrusted_source_template: str = RISK_DEFAULT
    source_change_enabled: bool = False
    source_change_mode: Literal['context', 'temporary'] = 'context'
    source_change_template: str = CHANGE_DEFAULT

    @model_validator(mode='before')
    @classmethod
    def follow_source_only(cls, value):
        if isinstance(value, dict):
            value = {**value, 'mode': 'intelligent', 'targets': []}
            value.pop('tool_events', None)
            if value.get('source_change_template') == LEGACY_CHANGE_DEFAULT:
                value['source_change_template'] = CHANGE_DEFAULT
            return value
        return value

    @field_validator('untrusted_source_template')
    @classmethod
    def validate_source_risk(cls, value):
        return validate_template(value)

    @field_validator('source_change_template')
    @classmethod
    def validate_source_change(cls, value):
        return validate_change_template(value)


class AgentPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona_id: str = ""
    model_id: str = ""
    @model_validator(mode="before")
    @classmethod
    def global_compression(cls, value):
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key not in ("compression_enabled", "compression_threshold")}
        return value


class ProgressReminderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    tool_threshold: int = Field(10, ge=1, le=1000)
    seconds_threshold: float = Field(60, ge=1, le=86400)
    mode: Literal['remind', 'require'] = 'remind'
    prompt: str = Field(
        '请使用 message_send 向当前主会话源简短说明刚刚完成了什么，以及接下来准备做什么。无需罗列工具，不要泄露当前会话源不应获知的信息。',
        min_length=1, max_length=10000)


class RequestRetrySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_retries: int = Field(3, ge=0, le=10)


class WebSearchSettings(BaseModel):
    provider: Literal['tavily', 'deepseek', 'searxng'] = 'tavily'
    api_key: str = ''
    deepseek_auth: Literal['key', 'provider'] = 'key'
    deepseek_api_key: str = ''
    deepseek_provider_id: str = ''
    searxng_url: str = ''
    searxng_api_key: str = ''

    def public(self):
        data = self.model_dump()
        for key in ('api_key', 'deepseek_api_key', 'searxng_api_key'):
            data[key + '_configured'] = bool(data.pop(key).strip())
        data['legacy_searxng'] = bool(data.pop('searxng_url'))
        return data


class MemorySettings(BaseModel):
    model_id: str = ''
    auto_memory: bool = True
    auto_recall: bool = True
    recall_limit: int = Field(5, ge=1, le=20)
    min_score: float = Field(0.3, ge=-1, le=1)
    legacy_provider_id: str = ''
    legacy_embedding_model: str = ''
    vector_route: str = ''
    vector_fingerprint: str = ''

    def public(self):
        return self.model_dump(exclude={'legacy_provider_id', 'legacy_embedding_model', 'vector_route', 'vector_fingerprint'})


class ArrangementScheduleSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    data: dict
    version: int = Field(ge=1)
    clock_version: int = Field(ge=1)
    clock_deadline: float | None = Field(default=None, allow_inf_nan=False)

    @field_validator('data', mode='before')
    @classmethod
    def schedule_rules(cls, value):
        from .system.arrangements.rules import validate
        return validate(value, config=True, legacy=True)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(default_factory=detect_zone)

    @field_validator('timezone')
    @classmethod
    def valid_timezone(cls, value):
        return validate_zone(value)

    _managed_models: dict[str, ModelConfig] = PrivateAttr(default_factory=dict)
    enabled: bool = False
    providers: list[ProviderConfig] = Field(default_factory=list)
    models: list[ModelConfig] = Field(default_factory=list)
    main_model_id: str = ""
    lightweight_model_id: str = ""
    tts_model_id: str = ""
    main_persona_id: str = "default"
    max_steps: int = Field(16, ge=1, le=64)
    unlimited_steps: bool = False
    context_chars: int = Field(1_048_576, ge=8000)
    plugins: list[str] = Field(default_factory=list)

    @field_validator('plugins')
    @classmethod
    def plugin_ids(cls, value):
        from .components import optional_ids
        return optional_ids(value)

    wake_prompt_template: str = DEFAULT_WAKE_PROMPT

    @field_validator("wake_prompt_template")
    @classmethod
    def wake_prompt_valid(cls, value):
        from .wake_prompt import validate_environment_template
        return validate_environment_template(value)

    progress_reminder: ProgressReminderSettings = Field(default_factory=ProgressReminderSettings)
    request_retry: RequestRetrySettings = Field(default_factory=RequestRetrySettings)
    compression_enabled: bool = True
    compression_mode: Literal["llm_summary", "truncate"] = "llm_summary"
    compression_threshold: float = Field(0.8, ge=0.1, le=0.95)
    compression_idle_threshold: float = Field(0.4, ge=0.1, le=0.95)
    compression_idle_min_minutes: float = Field(60, ge=1, le=1440)
    compression_idle_max_minutes: float = Field(90, ge=1, le=1440)
    conversation: ConversationSettings = Field(default_factory=ConversationSettings)
    conversation_source_trust: dict[str, bool] = Field(default_factory=dict)
    conversation_source_tool_events: dict[str, bool] = Field(default_factory=dict)
    conversation_source_fallback: dict[str, bool] = Field(default_factory=dict)
    arrangement_schedule: ArrangementScheduleSettings | None = None
    web_search: WebSearchSettings = Field(default_factory=WebSearchSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    agent_concurrency: int = Field(3, ge=1, le=8)
    main_fork_tools_enabled: bool = True
    agent_settings: dict[str, AgentPreferences] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def legacy_model(cls, value):
        if not isinstance(value, dict):
            return value
        value = dict(value)
        if "subagent_concurrency" in value:
            value.setdefault("agent_concurrency", value.pop("subagent_concurrency"))
        if isinstance(value.get("agent_settings"), dict):
            from .components import RETIRED
            value["agent_settings"] = {
                identifier: settings for identifier, settings in value["agent_settings"].items()
                if identifier.partition(":")[0] not in RETIRED
            }
        for retired in ("persona", "group_mode", "group_allowlist"):
            value.pop(retired, None)
        legacy = {key: value.pop(key) for key in ("llm_base", "llm_key", "llm_model", "lightweight_model") if key in value}
        if legacy and not value.get("providers") and (legacy.get("llm_key") or legacy.get("llm_model")):
            value["providers"] = [{"id": "legacy-provider", "name": "原供应商", "api_base": legacy.get("llm_base") or "https://api.deepseek.com/v1", "api_key": legacy.get("llm_key", "")}]
            value["models"] = [{"id": "legacy-main", "provider_id": "legacy-provider", "model_id": legacy.get("llm_model") or "deepseek-chat"}]
            value["main_model_id"] = "legacy-main"
            if legacy.get("lightweight_model"):
                value["models"].append({"id": "legacy-light", "provider_id": "legacy-provider", "model_id": legacy["lightweight_model"]})
                value["lightweight_model_id"] = "legacy-light"
        return value

    @model_validator(mode="after")
    def catalog(self):
        if self.compression_idle_min_minutes > self.compression_idle_max_minutes:
            raise ValueError('最短闲时不能大于最长闲时')
        provider_ids = [item.id for item in self.providers]
        model_ids = [item.id for item in self.models]
        if len(set(provider_ids)) != len(provider_ids) or len(set(model_ids)) != len(model_ids):
            raise ValueError("供应商或模型 ID 重复")
        if any(item.provider_id not in provider_ids for item in self.models):
            raise ValueError("模型关联的供应商不存在")
        if any(identifier and identifier not in model_ids and not identifier.startswith('managed-')
               for identifier in (self.main_model_id, self.lightweight_model_id)):
            raise ValueError("所选模型不存在")
        return self

    def model_entries(self):
        return [*self.models, *self._managed_models.values()]

    def ready(self):
        return self.enabled and self.model_ready()

    def selected_model(self, lightweight=False, model_id=None):
        main = self.agent_settings.get("main")
        identifier = model_id if model_id is not None else (
            self.lightweight_model_id if lightweight and self.lightweight_model_id else
            (main.model_id if main and main.model_id else self.main_model_id))
        model = next((item for item in self.model_entries() if item.id == identifier and item.enabled and item.capabilities.text), None)
        provider = next((item for item in self.providers if model and item.id == model.provider_id and item.enabled), None)
        return (provider, model) if provider and model else (None, None)

    def selected_embedding_model(self, model_id):
        model = next((item for item in self.model_entries() if item.id == model_id and item.enabled and item.capabilities.embedding), None)
        provider = next((item for item in self.providers if model and item.id == model.provider_id and item.enabled), None)
        return (provider, model) if provider and model else (None, None)

    def memory_model_id(self):
        memory = self.memory
        if memory.model_id or not (memory.legacy_provider_id and memory.legacy_embedding_model):
            return memory.model_id
        return next((model.id for model in self.model_entries()
                     if model.provider_id == memory.legacy_provider_id and model.model_id == memory.legacy_embedding_model
                     and model.capabilities.embedding), '')

    def model_ready(self):
        return self.selected_model()[0] is not None


class Config:
    def __init__(self):
        self.root = Path(os.environ.get("SAKUBOT_DATA", "./data"))
        plugin_root = self.root / 'plugins'
        self.fresh_install = (not any((self.root / name).exists() for name in ('config.json', 'sakubot.sqlite3', 'admin_token'))
            and (not plugin_root.exists() or (plugin_root.is_dir() and not any(plugin_root.iterdir()))))
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in ('plugins', 'plugin_data'):
            (self.root / directory).mkdir(mode=0o700, exist_ok=True)
        self.path = self.root / "config.json"
        raw = json.loads(self.path.read_text()) if self.path.exists() else {}
        legacy_processing = raw.pop("message_processing", None)
        migrated = 'timezone' not in raw
        schedule = raw.get('arrangement_schedule') or {}
        schedule_data = schedule.get('data', {})
        if 'timezone' in schedule_data:
            raw.setdefault('timezone', schedule_data.pop('timezone'))
            migrated = True
        if 'timezone' not in raw:
            raw['timezone'] = self._legacy_zone() or detect_zone()
        if isinstance(legacy_processing, dict):
            legacy_path = self.root / 'plugin_data' / 'legacy_message_processing.json'
            if not legacy_path.exists():
                self.atomic(legacy_path, json.dumps(legacy_processing, ensure_ascii=False, indent=2) + "\n")
            migrated = True
        self.legacy_persona = raw.get("persona", "")
        from .personas import extract_legacy_notices
        current = dict(raw)
        self.legacy_notices = extract_legacy_notices(current)
        self.settings = Settings.model_validate(current)
        set_zone(self.settings.timezone)
        if 'plugins' in raw and raw['plugins'] != self.settings.plugins:
            raw['plugins'] = self.settings.plugins
            migrated = True
        self.managed_owners = {}
        self.managed_models = {}
        if migrated:
            self.atomic(self.path, json.dumps(raw, ensure_ascii=False, indent=2) + '\n')
        token_path = self.root / "admin_token"
        if not token_path.exists():
            self.atomic(token_path, secrets.token_urlsafe(32) + "\n")
        self.token = token_path.read_text().strip()
        if not self.token:
            raise RuntimeError("admin_token 为空，请修复文件")

    def _legacy_zone(self):
        # Before managed settings, the arrangement clock lived only in SQLite.
        from contextlib import closing
        import sqlite3
        path = self.root / 'sakubot.sqlite3'
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='arrangement_settings'").fetchone():
                    row = db.execute('SELECT data FROM arrangement_settings WHERE id=1').fetchone()
                    if row:
                        return json.loads(row[0]).get('timezone')
        return None

    def migrate_builtin_settings(self, store):
        updates = {}
        legacy_web = self.root / 'plugin_data' / 'web' / 'config.json'
        if 'web_search' not in self.settings.model_fields_set and legacy_web.is_file():
            old = json.loads(legacy_web.read_text(encoding='utf-8-sig'))
            if old.get('provider') == 'searxng' and 'base_url' in old:
                old.update(searxng_url=old['base_url'], searxng_api_key=old.get('api_key', ''), api_key='')
            updates['web_search'] = WebSearchSettings.model_validate(old)
        if 'memory' not in self.settings.model_fields_set:
            old = store.kv_get('memory:settings')
            if old is not None:
                if 'model_id' not in old:
                    old = {**old, 'legacy_provider_id': old.get('provider_id', ''),
                           'legacy_embedding_model': old.get('embedding_model', '')}
                updates['memory'] = MemorySettings.model_validate(old)
        if 'conversation_source_trust' not in self.settings.model_fields_set:
            old = store.kv_get('conversation.source_trust')
            if isinstance(old, dict):
                updates['conversation_source_trust'] = {key: value is True for key, value in old.items()}
        if updates:
            self.save(self.settings.model_copy(update=updates), require_ready=False)

    @staticmethod
    def atomic(path, content):
        temp = path.with_suffix(".tmp")
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            file.write(content)
        os.replace(temp, path)

    def replace_managed_models(self, owner, models):
        records = {}
        providers = {provider.id for provider in self.settings.providers}
        manual = {model.id for model in self.settings.models}
        for model in models:
            if model.id in records or model.id in manual or self.managed_owners.get(model.id, owner) != owner:
                raise ValueError('插件模型条目 ID 冲突')
            if model.provider_id not in providers:
                raise ValueError('插件模型的供应商不存在')
            records[model.id] = model
        self.managed_models = {key: value for key, value in self.managed_models.items()
                               if self.managed_owners[key] != owner} | records
        self.managed_owners = {key: value for key, value in self.managed_owners.items()
                               if value != owner} | dict.fromkeys(records, owner)
        self.settings._managed_models = self.managed_models

    def save(self, settings, *, require_ready=True):
        settings._managed_models = self.managed_models
        if require_ready and settings.enabled and not settings.ready():
            raise ValueError("启用前请选择已启用的主模型")
        self.atomic(self.path, settings.model_dump_json(indent=2) + "\n")
        self.settings = settings
        set_zone(settings.timezone)

    def public(self):
        data = self.settings.model_dump()
        for provider in data["providers"]:
            provider["api_key_configured"] = bool(provider.pop("api_key"))
        data["models"] = [
            {**model.model_dump(), "effective_context_window": model.effective_window(),
             **({"managed_by": self.managed_owners[model.id]} if model.id in self.managed_owners else {})}
            for model in self.settings.model_entries()
        ]
        data["main_session"] = {"type": "main"}
        data.pop('conversation_source_trust')
        data.pop('conversation_source_tool_events')
        data.pop('conversation_source_fallback')
        schedule = data['arrangement_schedule']
        data['arrangement_schedule'] = {**schedule['data'], 'timezone': self.settings.timezone} if schedule else None
        data['web_search'] = self.settings.web_search.public()
        data['memory'] = {**self.settings.memory.public(), 'model_id': self.settings.memory_model_id()}
        return data
