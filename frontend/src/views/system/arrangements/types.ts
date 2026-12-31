import { systemZone } from '../../../timezone'
import type { ArrangementFrequency } from '../../../types'

export interface StateRule { state_id: string; operator: 'eq' | 'ne'; value: unknown }
export interface Conditions { state_conditions: StateRule[]; condition_mode: 'all' | 'any' }
export interface Definition extends Conditions {
  name: string; enabled: boolean; priority: number; daily_max: number | null
  start_time: string | null; end_time: string | null
}
export interface Configuration extends Conditions, ArrangementFrequency {
  start_time: string; end_time: string; timezone: string
}
export interface Arrangement {
  id: string; version: number; data: Definition; event_source: string
  today_count: number; eligible: boolean; reason: string
  bindings: Binding[]; wildcard_bindings: Binding[]; binding_count: number
}
export interface StateOption {
  id: string; name: string; type: string; value: unknown; status: string; values: Record<string, string>
}
export interface Round {
  id: string; at: number; arrangement_id: string; delivery_status: string; error: string
  data: { reason: string; name: string; candidate_count: number }
  payload: { today_count?: number }
}
export interface Catalog {
  config: { data: Configuration; version: number; next_at: number | null; last_result: { reason?: string; name?: string; at?: number } }
  reason: string; local_date: string; items: Arrangement[]; states: StateOption[]; pending_deliveries: number
}
export const emptyConditions = (): Conditions => ({ state_conditions: [], condition_mode: 'all' })
export const newDefinition = (): Definition => ({ name: '', enabled: true, priority: 3, daily_max: 1, start_time: null, end_time: null, ...emptyConditions() })
export const newConfiguration = (): Configuration => ({ enabled: true, start_time: '09:00', end_time: '23:00', timezone: systemZone.value, interval_minutes: 60, jitter_minutes: 15, ...emptyConditions() })
import type { Binding } from '../../../components/events/types'
