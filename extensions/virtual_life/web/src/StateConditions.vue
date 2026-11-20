<script setup lang="ts">
import type { Conditions, StateCondition, StateOption } from './types'

const settings = defineModel<Conditions>({ required: true })
const props = defineProps<{ catalog: StateOption[]; disabled: boolean }>()
const state = (rule: StateCondition) => props.catalog.find((entry) => entry.id === rule.state_id)
function choices(rule: StateCondition) {
  const selected = state(rule)
  if (selected?.values && Object.keys(selected.values).length) {
    return Object.entries(selected.values).map(([value, label]) => ({ value, label }))
  }
  return selected?.type === 'boolean' ? [
    { value: 'true', label: '是' }, { value: 'false', label: '否' },
  ] : []
}
function setValue(rule: StateCondition, value: string) {
  const type = state(rule)?.type
  if (type === 'number') rule.value = value.trim() ? Number(value) : ''
  else if (type === 'boolean') rule.value = value === 'true'
  else rule.value = value
}
function displayValue(rule: StateCondition) {
  return state(rule)?.type === 'json' && typeof rule.value !== 'string'
    ? JSON.stringify(rule.value) : String(rule.value ?? '')
}
</script>

<template>
  <SCard>
    <template #header><strong>状态条件</strong></template>
    <div class="options">
      <SSelect v-model="settings.condition_mode" :disabled="disabled" aria-label="匹配方式">
        <option value="all">全部满足</option><option value="any">任意满足</option>
      </SSelect>
      <SSelect v-model="settings.unknown_state_policy" :disabled="disabled" aria-label="未知状态">
        <option value="block">未知时阻止</option><option value="allow">未知时允许</option>
      </SSelect>
    </div>
    <div v-for="(rule, index) in settings.state_conditions" :key="index" class="rule">
      <SSelect v-model="rule.state_id" :disabled="disabled" aria-label="状态" @change="rule.value = ''">
        <option v-if="!state(rule)" :value="rule.state_id">{{ rule.state_id || '选择状态' }}</option>
        <option v-for="row in catalog" :key="row.id" :value="row.id">{{ row.name }} · {{ row.id }}</option>
      </SSelect>
      <SSelect v-model="rule.operator" :disabled="disabled" aria-label="比较方式">
        <option value="eq">等于</option><option value="ne">不等于</option>
      </SSelect>
      <SSelect
        v-if="choices(rule).length"
        :model-value="String(rule.value ?? '')" :options="choices(rule)" :disabled="disabled" aria-label="目标值"
        @update:model-value="setValue(rule, $event)"
      />
      <SInput
        v-else
        :model-value="displayValue(rule)" :type="state(rule)?.type === 'number' ? 'number' : 'text'" step="any"
        aria-label="目标值" @update:model-value="setValue(rule, $event)"
      />
      <SButton type="button" @click="settings.state_conditions.splice(index, 1)">删除</SButton>
    </div>
    <div class="actions">
      <SButton type="button" :disabled="settings.state_conditions.length >= 50" @click="settings.state_conditions.push({ state_id: '', operator: 'eq', value: '' })">新增条件</SButton>
    </div>
  </SCard>
</template>

<style scoped>
.options, .actions { display: flex; gap: 10px; flex-wrap: wrap; }
.actions { justify-content: flex-end; margin-top: 12px; }
.rule { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1fr) auto; gap: 10px; margin-top: 12px; }
@media (max-width: 650px) { .rule { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
