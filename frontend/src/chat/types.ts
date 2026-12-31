export interface Message {
  id: number
  uid: string
  client_id?: string
  at: number
  source: string
  label: string
  text: string
  status: string
  kind?: string
  wake_stage?: string
  role: 'user' | 'assistant' | 'event'
  meta: Record<string, unknown>
  target: string
  persona_id?: string
  persona_name?: string
  persona_avatar?: string
}

export interface ChatPersona {
  persona_id?: string
  persona_name?: string
  persona_avatar?: string
}

export interface ModelStep {
  request_id: string
  run_id: string
  step: number
  content: string
  status: string
}

export interface Pending {
  id: string
  text: string
  status: 'sending' | 'failed'
  error?: string
  sent_at?: number
}

export interface ProcessEntry {
  key: string
  kind: 'model' | 'tool' | 'compression'
  at: number
  status: string
  finished?: number | null
  step?: number
  name?: string
  plugin_id?: string
  display?: { label?: string; icon?: string }
  arguments?: unknown
  output?: unknown
  error?: string
}

export interface ProcessRun {
  id: string
  event_id: number
  status: string
  entries: ProcessEntry[]
}

export interface Snapshot {
  context_revision: number
  context_cutoff: number
  messages: Message[]
  before: number | null
  has_more: boolean
  live: ModelStep[]
  running: RunningRun | null
  sequence: number
  processes: ProcessRun[]
  enabled?: boolean
}

export interface RunningRun extends ChatPersona {
  id: string
  event_id: number
  started: number
}

export interface ChatStatus {
  timezone: string
  version: string
  enabled: boolean
  configured: boolean
  agents_revision: string
  registry_revision: string
  main_context_usage: null | { percent: number; estimated: boolean }
  running: null | ({ id: string; event_id: number; started: number; kind?: string } & ChatPersona)
  queue: { status: string; count: number }[]
  error: string
}

export interface AgentSummary {
  id: string
  name?: string
  ready?: boolean
  enabled?: boolean
}

export type SocketState = 'connecting' | 'online' | 'offline'

export type LivePacket = Record<string, any> & { type: string; sequence?: number }

export interface TimelineMessage {
  id: number
  uid: string
  at: number
  meta: Record<string, unknown>
}

export interface TimelineEntry {
  key: string
  kind: 'model' | 'tool' | 'compression'
  at: number
  name?: string
}

export interface TimelineRun<E extends TimelineEntry> {
  id: string
  event_id: number
  entries: E[]
}

export type TimelineItem<M, E> =
  | { kind: 'message'; key: string; message: M }
  | { kind: 'tools'; key: string; runId: string; entries: E[] }
  | { kind: 'compression'; key: string; runId: string; entry: E }
