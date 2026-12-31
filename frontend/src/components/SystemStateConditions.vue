<script setup lang="ts">
import { reactive } from 'vue'

interface Rule { state_id: string; operator: 'eq' | 'ne'; value: unknown }
interface State { id: string; name: string; type: string; status: string; values: Record<string, string> }
const rules = defineModel<Rule[]>('rules', { required: true })
const mode = defineModel<'all' | 'any'>('mode', { required: true })
const props = defineProps<{ catalog: State[]; disabled?: boolean }>()
const texts = reactive(new Map<Rule, string>())
const keys = new WeakMap<Rule, number>()
let nextKey = 0
function key(rule: Rule) {
  if (!keys.has(rule)) keys.set(rule, ++nextKey)
  return keys.get(rule)!
}
const state = (rule: Rule) => props.catalog.find(row => row.id === rule.state_id)
const labels: Record<string, string> = { valid: '有效', unknown: '未知', unavailable: '不可用' }
function choices(rule: Rule) {
  const row = state(rule)
  if (row && Object.keys(row.values || {}).length) return Object.entries(row.values).map(([value, label]) => ({ value, label }))
  return row?.type === 'boolean' ? [{ value: 'true', label: '是' }, { value: 'false', label: '否' }] : []
}
function convert(rule: Rule, value: string): unknown {
  const type = state(rule)?.type
  if (type === 'number') {
    const number = Number(value)
    if (!value.trim() || !Number.isFinite(number)) throw new Error('请输入有限数值')
    return number
  }
  if (type === 'boolean') return value === 'true'
  if (type === 'json') return JSON.parse(value)
  return value
}
function changeState(rule: Rule) {
  texts.delete(rule)
  const first = choices(rule)[0]
  rule.value = first ? convert(rule, first.value) : state(rule)?.type === 'number' ? 0 : state(rule)?.type === 'json' ? null : ''
}
function display(rule: Rule) {
  return texts.get(rule) ?? (state(rule)?.type === 'json' ? JSON.stringify(rule.value) : String(rule.value ?? ''))
}
function input(rule: Rule, event: Event) {
  const element = event.target as HTMLInputElement
  texts.set(rule, element.value)
  try { rule.value = convert(rule, element.value); element.setCustomValidity('') }
  catch { element.setCustomValidity(state(rule)?.type === 'json' ? '请输入有效 JSON' : '请输入有限数值') }
}
</script>

<template>
  <div class="state-conditions">
    <div class="condition-actions">
      <SSelect v-model="mode" :disabled="disabled" aria-label="状态条件组合"><option value="all">全部满足</option><option value="any">任一满足</option></SSelect>
      <SButton type="button" :disabled="disabled" @click="rules.push({state_id: '', operator: 'eq', value: ''})">新增条件</SButton>
    </div>
    <div v-for="(rule, index) in rules" :key="key(rule)" class="condition-row">
      <SSelect v-model="rule.state_id" :disabled="disabled" aria-label="状态" required @change="changeState(rule)">
        <option v-if="!state(rule)" :value="rule.state_id">{{ rule.state_id || '选择状态' }}</option>
        <option v-for="row in catalog" :key="row.id" :value="row.id">{{ row.name }} · {{ row.id }} · {{ labels[row.status] || row.status }}</option>
      </SSelect>
      <SSelect v-model="rule.operator" :disabled="disabled" aria-label="判断方式"><option value="eq">是</option><option value="ne">非</option></SSelect>
      <SSelect v-if="choices(rule).length" :model-value="String(rule.value)" :disabled="disabled" :options="choices(rule)" aria-label="目标值" @update:model-value="rule.value = convert(rule, String($event))" />
      <SInput v-else :key="rule.state_id" :model-value="display(rule)" :disabled="disabled" :type="state(rule)?.type === 'number' ? 'number' : 'text'" step="any" aria-label="目标值" @input="input(rule, $event)" />
      <SButton type="button" :disabled="disabled" aria-label="删除条件" @click="rules.splice(index, 1)">删除</SButton>
    </div>
  </div>
</template>

<style scoped>
.condition-actions{display:flex;gap:10px;align-items:center}.condition-actions .s-select{min-width:130px}
.condition-row > .s-select { width:100%; min-width:0; }
.condition-row{display:grid;grid-template-columns:minmax(0,2fr) 100px minmax(0,1fr) auto;gap:8px;margin-top:10px}
@media(max-width:650px){.condition-row{grid-template-columns:minmax(0,1fr) 100px}.condition-row>:nth-child(3){grid-column:1}}
</style>
