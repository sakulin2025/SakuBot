<script setup lang="ts">
import { computed, formatDate, ref, usePluginHost, watch } from '@sakubot/ui'

const factors = {
  mood: '心情',
  energy: '精力',
  loneliness: '孤独感',
} as const
type Factor = keyof typeof factors
type BaseFactorSettings = {
  enabled: boolean
  baseline: number
}
type RhythmicSettings = BaseFactorSettings & {
  rate_per_hour: number
  half_life_hours: number
  amplitude: number
  period_hours: number
}
type EnergySettings = BaseFactorSettings & {
  recovery_per_hour: number
  activity_drain_per_hour: number
}
type EmotionSettings = {
  factors: { mood: RhythmicSettings; energy: EnergySettings; loneliness: RhythmicSettings & { contact_relief: number } }
  evaluate: boolean
  evaluation_interval: number
}
type EmotionView = EmotionSettings & {
  values: Partial<Record<Factor, number>>
  updates: { factor: Factor; previous?: number; value: number; reason?: string; source: string; at: number }[]
  evaluation: { state: string; reason?: string; at?: number }
  energy_mode?: 'idle' | 'rest' | 'working'
  tuned_by?: string
}

const props = defineProps<{ data: EmotionView }>()
const emit = defineEmits<{ saved: [] }>()
const host = usePluginHost()
const draft = ref<EmotionSettings>()
const saved = ref('')
const saving = ref(false)
const error = ref('')
const dirty = computed(() => !!draft.value && JSON.stringify(draft.value) !== saved.value)
const fields = [
  { key: 'baseline', label: '基准值', min: 0, max: 100 },
  { key: 'rate_per_hour', label: '每小时变化量', min: -100, max: 100 },
  { key: 'half_life_hours', label: '回归半衰期（小时）', min: 0, max: 8760 },
  { key: 'amplitude', label: '正弦振幅', min: 0, max: 100 },
  { key: 'period_hours', label: '正弦周期（小时）', min: 0, max: 8760 },
] as const
const energyFields = [
  { key: 'baseline', label: '初始精力' },
  { key: 'recovery_per_hour', label: '空闲及休息恢复量（每小时）' },
  { key: 'activity_drain_per_hour', label: '活动消耗量（每小时）' },
] as const
const energyLabels = { idle: '空闲恢复', rest: '休息恢复', working: '活动消耗' }
const evaluationLabels: Record<string, string> = {
  idle: '待评估', running: '评估中', updated: '已更新', unchanged: '无变化', failed: '评估失败',
}
const sourceLabels: Record<string, string> = {
  conversation: '主会话互动', reflection: '反思', review: '情绪核实', incomplete: '活动未反思',
  activity: '活动消耗',
}
const recentUpdates = computed(() => [...props.data.updates].sort((a, b) => b.at - a.at))
const score = (value?: number) =>
  value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })

watch(
  () => JSON.stringify({
    factors: props.data.factors,
    evaluate: props.data.evaluate,
    evaluation_interval: props.data.evaluation_interval,
  }),
  (next) => {
    if (dirty.value || saving.value) return
    draft.value = JSON.parse(next)
    saved.value = next
  },
  { immediate: true },
)

async function save() {
  if (!draft.value || !dirty.value || saving.value) return
  saving.value = true
  error.value = ''
  const payload = JSON.stringify(draft.value)
  try {
    await host.api('emotion', JSON.parse(payload))
    saved.value = payload
    host.toast('已保存')
    emit('saved')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form v-if="draft" class="emotion-form" @submit.prevent="save">
    <fieldset :disabled="saving">
      <div v-if="data.tuned_by" class="parameter-source">
        <STag :label="data.tuned_by === 'persona' ? '人格初始化' : '手动参数'" />
      </div>
      <div class="factor-grid">
        <SCard v-for="(label, factor) in factors" :key="factor">
          <template #header>
            <div class="card-head">
              <strong>{{ label }}</strong>
              <SSwitch v-model="draft.factors[factor].enabled" :label="'启用' + label + '变化'" />
            </div>
          </template>
          <div class="factor-score">
            <strong>{{ score(data.values[factor]) }}</strong>
            <STag
              v-if="factor === 'energy' && data.energy_mode"
              :label="data.factors.energy.enabled ? energyLabels[data.energy_mode] : '已停用'"
            />
          </div>
          <div v-if="factor === 'energy'" class="factor-fields">
            <label v-for="field in energyFields" :key="field.key">
              <span>{{ field.label }}</span>
              <SInput v-model.number="draft.factors.energy[field.key]" type="number" min="0" max="100" step="any" required />
            </label>
          </div>
          <div v-else class="factor-fields">
            <label v-for="field in fields" :key="field.key">
              <span>{{ field.label }}</span>
              <SInput
                v-model.number="draft.factors[factor][field.key]"
                type="number" :min="field.min" :max="field.max" step="any" required
              />
            </label>
            <label v-if="factor === 'loneliness'">
              <span>主会话互动缓解量</span>
              <SInput v-model.number="draft.factors.loneliness.contact_relief" type="number" min="0" max="100" step="any" required />
            </label>
          </div>
        </SCard>
      </div>

      <SCard>
        <template #header>
          <div class="card-head">
            <strong>模型评估</strong>
            <SSwitch v-model="draft.evaluate" label="启用模型评估" />
          </div>
        </template>
        <div class="evaluation">
          <label>
            <span>评估间隔（分钟）</span>
            <SInput v-model.number="draft.evaluation_interval" type="number" min="1" max="1440" step="1" required />
          </label>
          <div class="evaluation-status">
            <STag :label="data.evaluate ? evaluationLabels[data.evaluation.state] || data.evaluation.state : '已停用'" />
            <span v-if="data.evaluation.at">{{ formatDate(data.evaluation.at) }}</span>
          </div>
        </div>
        <p v-if="data.evaluation.reason" :class="{ error: data.evaluation.state === 'failed' }">{{ data.evaluation.reason }}</p>
      </SCard>
    </fieldset>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="actions">
      <SButton type="submit" variant="primary" :disabled="!dirty" :loading="saving">保存</SButton>
    </div>
  </form>

  <SCard>
    <template #header><strong>情绪记录</strong></template>
    <div v-if="recentUpdates.length" class="table-scroll">
      <STable>
        <thead><tr><th>因素</th><th>变化</th><th>原因</th><th>来源</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="(update, index) in recentUpdates" :key="update.factor + ':' + update.at + ':' + index">
            <td>{{ factors[update.factor] || update.factor }}</td>
            <td>{{ score(update.previous) }} → {{ score(update.value) }}</td>
            <td>{{ update.reason || '—' }}</td>
            <td>{{ sourceLabels[update.source] || update.source }}</td>
            <td>{{ formatDate(update.at) }}</td>
          </tr>
        </tbody>
      </STable>
    </div>
    <SEmpty v-else />
  </SCard>
</template>

<style scoped>
.parameter-source { margin-bottom: 12px; }
.emotion-form { margin: 20px 0; }
fieldset { display: grid; gap: 16px; border: 0; margin: 0; padding: 0; min-width: 0; }
.factor-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.card-head, .evaluation-status, .actions { display: flex; align-items: center; gap: 12px; }
.card-head { justify-content: space-between; }
.factor-score { display: flex; align-items: center; gap: 12px; margin: 0 0 16px; }
.factor-score strong { font-size: 26px; font-weight: 650; font-variant-numeric: tabular-nums; }
.factor-fields { display: grid; gap: 12px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
label { display: grid; gap: 5px; font-size: 13px; }
.evaluation { display: flex; align-items: end; flex-wrap: wrap; gap: 16px; }
.evaluation-status { flex-wrap: wrap; min-height: 40px; color: var(--muted); font-size: 13px; }
.actions { justify-content: flex-end; margin-top: 12px; }
.table-scroll { overflow-x: auto; }
.error { color: var(--negative); }
@media (max-width: 920px) { .factor-grid { grid-template-columns: 1fr; } }
</style>
