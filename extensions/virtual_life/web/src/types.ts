export interface LifeConfig {
  wake_mode: 'normal' | 'virtual'
  autonomous_enabled: boolean
  main_idle_minutes: number
  interval_min_minutes: number
  interval_max_minutes: number
  daily_limit: number
  sleep_start: string
  sleep_end: string
  reflection_time: string
  default_prompt: string
  loneliness_rate?: number
  loneliness_relief?: number
  loneliness_threshold?: number
  loneliness_prompt?: string
  energy_cost?: number
  energy_recovery_per_hour?: number
  state_conditions: StateCondition[]
  condition_mode: 'all' | 'any'
  unknown_state_policy: 'allow' | 'block'
}

export interface StateCondition {
  state_id: string
  operator: 'eq' | 'ne'
  value: unknown
}

export type Conditions = Pick<LifeConfig, 'state_conditions' | 'condition_mode' | 'unknown_state_policy'>

export interface StateOption {
  id: string
  name: string
  type: 'string' | 'number' | 'boolean' | 'json'
  values?: Record<string, string>
}

export interface Mood {
  name: string
  intensity: number
}

export interface LifePlan {
  id: string
  title: string
  guidance: string
  priority: number
  lifetime: 'once' | 'permanent'
  daily_limit: number
  used_today: number
  start?: string
  end?: string
  expires_at?: string | number | null
  min_energy?: number
  min_loneliness?: number
  consumed_at?: number | null
}

export interface Activity {
  uid: string
  at: number
  kind: string
  source: string
  outcome: string
  plan_title?: string
}

export interface LifeStatus {
  config: LifeConfig
  energy: number
  loneliness: number
  mood: Mood | null
  next_mood: Mood | null
  next_activity_at: number | null
  last_reflection: number
  asleep: boolean
  pending: boolean
  paused: boolean
  pause_reason: string
  resume_at: number | null
  conditions_met: boolean
  today: number
  activities: Activity[]
  plans: LifePlan[]
  state_catalog: StateOption[]
}
