export interface Executor {
  name?: string; target_kind: 'wake' | 'script'; prompt?: string; wake_details?: string
  script_id?: string; params?: Record<string, unknown>; enabled?: boolean
  on_failure?: 'none' | 'wake' | 'notify'; failure_threshold?: number; cooldown_seconds?: number
  send_result_to_source?: boolean; source_params?: Record<string, unknown>
}
export interface Binding extends Executor { id: string; source: string; version: string; available?: boolean; reason?: string }
export interface BindingChange extends Executor { action?: 'save' | 'delete'; id?: string; expected_version?: string }
export interface ScriptOption { id: string; name: string; enabled: boolean; parameters: any }
export const newExecutor = (): Executor => ({ target_kind: 'wake', name: '', prompt: '', wake_details: '', script_id: '', params: {}, enabled: true, on_failure: 'none', failure_threshold: 1, cooldown_seconds: 3600, send_result_to_source: true })
export function editBinding(row: Binding): BindingChange {
  const {id, version, name, target_kind, prompt, wake_details, script_id, params, enabled, on_failure, failure_threshold, cooldown_seconds, send_result_to_source, source_params} = row
  return JSON.parse(JSON.stringify({action: 'save', id, expected_version: version, name, target_kind, prompt, wake_details, script_id, params, enabled, on_failure, failure_threshold, cooldown_seconds, send_result_to_source, source_params}))
}
export function bindingChanges(rows: BindingChange[]) {
  return rows.map(row => row.action === 'delete' ? { action: 'delete', id: row.id, expected_version: row.expected_version } : Object.fromEntries(Object.entries(row).filter(([key, value]) => !(key === 'name' && !value))))
}
export function executorSummary(rows: Binding[] = [], inherited: Binding[] = []) {
  if (!rows.length) return inherited.length ? '仅通配绑定' : '未绑定'
  return rows.map(row => (row.enabled === false ? '已停用 · ' : '') + (row.name || (row.target_kind === 'wake' ? '唤醒主智能体' : '运行脚本'))).join('、')
}
