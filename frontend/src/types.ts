import type { components } from './api-schema'
export type Configuration = components['schemas']['Configuration']
export type Provider = components['schemas']['PublicProvider']
export interface Capabilities {
  text: boolean
  image: boolean
  audio: boolean
  tools: boolean
  embedding: boolean
  tts: boolean
  asr: boolean
}
export type SpeechKind = 'tts' | 'asr'
export interface SpeechSettings {
  api: string
  voice: string
  format: 'wav' | 'mp3'
  instruction: string
  language: string
}
export interface SpeechStatus {
  state: 'disabled' | 'needs_configuration' | 'untested' | 'passed' | 'failed'
  message: string
  at?: number
}
export interface ModelMetadata {
  context_window: number
  capabilities: Partial<Capabilities>
  source: string
  fetched_at: number
}
export interface ModelEntry {
  id: string
  name: string
  provider_id: string
  model_id: string
  enabled: boolean
  capabilities: Capabilities
  extra_body: Record<string, unknown>
  context_window: number
  effective_context_window: number
  embedding_dimensions: number
  speech?: SpeechSettings | null
  managed_by?: string
  metadata: ModelMetadata
}
export interface AvailableModel {
  model_id: string
  name: string
  capabilities: Capabilities
  metadata: ModelMetadata
}
export interface ToolInfo {
  plugin_id: string
  name: string
  description: string
}
export interface FunctionInfo extends ToolInfo {
  source_label?: string
  exposure: 'core' | 'deferred' | 'internal'
  audience: 'main' | 'all'
  parameters: Record<string, unknown>
  available: boolean
}
export interface ArrangementFrequency {
  enabled: boolean
  interval_minutes: number
  jitter_minutes: number
}
export type Status = components['schemas']['Status']
export interface Setup {
  steps: {
    key: string
    title: string
    icon: string
    path: string
    completed: boolean
    optional: boolean
    plugin_id: string
  }[]
  completed: Record<string, boolean>
  optional: string[]
  plugins: { name: string; label: string; required: boolean; selected: boolean; loaded: boolean }[]
}
export interface EventRecord {
  id: number | string
  uid: string
  run_id?: string
  at: number
  kind: string
  source: string
  actor: string
  label: string
  target: string
  text: string
  injection_count?: number | null
  tool_count?: number | null
  meta: string
  status: string
  priority: number
  expires: number
  error: string
}
export interface RequestMessageSource {
  kind: string
  event_id?: number
  source?: string
}
export interface WakeDetailMessage {
  index: number
  message: unknown
  source: RequestMessageSource
  tail?: MessageTailDecision | null
}
export interface MessageTailField {
  key: string
  label: string
  value: string | null
  identity?: string
  status: 'sent' | 'unchanged' | 'missing'
  reason: 'added' | 'changed' | 'unchanged' | 'missing' | 'restored'
}
export interface MessageTailDecision {
  baseline: string | null
  restored?: boolean
  categories: {
    name: string
    source: string
    status: 'sent' | 'partial' | 'unchanged' | 'missing'
    reason?: string
    fields: MessageTailField[]
  }[]
}
export interface WakeDetail {
  id: string
  status: string
  error: string
  step: number | null
  request_state: 'recorded' | 'not_submitted' | 'unavailable'
  messages: WakeDetailMessage[]
  injections: WakeDetailMessage[]
}
export interface Memory {
  key: string
  text: string
  source: string
  updated: number
}
export interface Person {
  id: string
  data: { id: string; nickname: string; aliases: string[]; groups: Record<string, string> }
  updated: number
}
export interface Task {
  id: string
  status: string
  updated: number
  data: {
    run_id?: string
    goal: string
    progress?: string
    progress_at?: number
    tool_rounds?: number
    context?: string
    result?: string
    created: number
    finished?: number
  }
}
export interface Schedule {
  id: string
  next_at: number
  data: {
    name: string
    content: string
    mode: string
    at?: string
    interval_seconds?: number
    script_id?: string
    script_params?: Record<string, unknown>
    daily_time?: string
    timezone?: string
    legacy_target?: string
    send_result_to_source?: boolean
    enabled: boolean
    include_context: boolean
  }
}
export interface Run {
  id: string
  event_id: number | null
  started: number
  finished: number | null
  status: string
  error: string
  trace?: string
}
export interface Delivery {
  id: string
  target: string
  text: string
  action: string
  params: string
  status: string
  result: string
  error: string
  at: number
}

export interface MarketplaceWeb {
  build: 'sdk' | 'prebuilt' | 'none'
  sdk_version?: string
  sdk_commit?: string
  generation?: number
}
export interface PluginMarketplaceBinding {
  revision?: number
  web?: MarketplaceWeb
  source_id: string
  source_name: string
  plugin_id: string
  use_mirror?: boolean
  version?: string
  updated_at?: string
  package_id: string
}
export interface PluginSource {
  development?: boolean
  marketplace?: PluginMarketplaceBinding | null
  path?: string
  changed?: boolean
  unavailable?: boolean
  fingerprint?: string
  applied_at?: number
  page?: { mode: string; sdk_version?: string }
}
export interface PluginUpdateInfo {
  version: string
  revision: number
  source_id: string
  source_name: string
  package_id: string
  installed_version?: string
  installed_revision?: number
}
export type UpdateMode = 'incremental' | 'image_required' | 'unknown'
export interface LatestReleaseInfo {
  version: string
  tag: string
  url: string
  published_at: string
  runtime_version?: number | null
  min_runtime_version?: number | null
  update_mode?: UpdateMode
  runtime_upgrade_optional?: boolean
}
export interface UpdateCheckResult {
  system: {
    current: string
    current_runtime_version?: number
    latest: LatestReleaseInfo | null
    available: boolean
    ignored_version: string
    error?: string
  }
  plugins: {
    revision: number
    checked_at: number
    available: number
    updates: Record<string, PluginUpdateInfo>
    failed_sources?: { id: string; name: string; error: string }[]
    error?: string
  }
}
export interface PluginInfo {
  preinstalled?: boolean
  has_settings?: boolean
  configured?: boolean
  builtin: boolean
  name: string
  label: string
  description?: string
  required: boolean
  selected: boolean
  loaded: boolean
  state: 'enabled' | 'disabled' | 'unavailable' | 'pending_configuration'
  available: boolean
  reason: string
  icon: string
  icon_url?: string
  icon_background?: string
  icon_monochrome?: boolean
  version?: string
  source?: PluginSource
  update_available?: boolean
  update?: PluginUpdateInfo
}
export interface MarketplaceCategory {
  id: string
  label: string
}
export interface MarketplaceSource {
  local_market?: boolean
  id: string
  name: string
  kind: 'github' | 'url'
  repository: string
  branch: string
  path: string
  url: string
  enabled: boolean
  builtin: boolean
  status: 'ok' | 'stale' | 'error' | 'disabled'
  error: string
  fetched_at: number
  plugin_count: number
  submit_pr_url: string
  repository_url: string
  registry_repository: string
  registry_branch: string
}
export interface MarketplaceSettings {
  raw_mirror: string
  git_mirror: string
  github_token_configured: boolean
}
export interface MarketplaceAuthor {
  name: string
  github: string
  url: string
}
export interface MarketplacePlugin {
  runtime_id: string
  id: string
  name: string
  summary: string
  author: MarketplaceAuthor
  package_id: string
  publisher: string
  artifact: { url: string; sha256: string }
  conflict: boolean
  homepage: string
  category: string
  tags: string[]
  icon: string
  icon_data?: string
  icon_background?: string
  icon_monochrome?: boolean
  license: string
  version: string
  requires_sakubot: string
  page_mode: MarketplaceWeb['build']
  web: MarketplaceWeb
  revision: number
  installed_revision: number
  dependencies: string[]
  updated_at: string
  source_id: string
  source_name: string
  submit_pr_url: string
  mirror_repo: string
  compatible: boolean
  compatibility_reason: string
  installed: boolean
  installed_version: string
  update_available: boolean
}
export interface MarketplaceSnapshot {
  sakubot_version: string
  categories: MarketplaceCategory[]
  sources: MarketplaceSource[]
  settings: MarketplaceSettings
  items: MarketplacePlugin[]
  tags: string[]
  default_repository: string
}
export interface SystemOperation {
  id: string
  action: string
  status: string
  error: string
  result: {
    name?: string
    commit?: string
    previous_commit?: string
    updated?: boolean
    installed?: boolean
    enabled?: boolean
    message?: string
    dependencies_changed?: boolean
    [key: string]: unknown
  }
  logs?: string
}
export interface PluginPage {
  plugin_id: string
  id: string
  title: string
  group_id: string
  group: string
  icon: string
  icon_url?: string
  icon_background?: string
  icon_monochrome?: boolean
  order: number
  group_order: number
  route: string
  url: string
  aliases: string[]
}
export interface PluginRegistry {
  revision: string
  pages: PluginPage[]
  plugins: PluginInfo[]
}
export type Persona = components['schemas']['Persona']
export interface LogRecord {
  id: number
  at: number
  level: string
  source: string
  event: string
  run_id: string
  tool_call_id: number | null
  data: string
}
export interface ToolCall {
  id: number
  run_id: string
  call_id: string
  tool_name: string
  plugin_id: string
  origin: string
  arguments: string
  output: string
  status: string
  started: number
  finished: number | null
  error: string
}

export type AgentInfo = components['schemas']['AgentInfo']
export type AgentCatalog = components['schemas']['Agents']

export interface RequestMessageOrigin {
  role: string
  source: string
}

export interface RequestPrefixComparison {
  baseline: 'same_wake' | 'previous_wake' | 'source_agent' | 'none'
  prompt_version?: string | null
  shared_messages?: number
  difference?: {
    index: number
    previous: RequestMessageOrigin | null
    current: RequestMessageOrigin | null
  } | null
  model_changed?: boolean
  tools_changed?: boolean
  parameters_changed?: boolean
}
