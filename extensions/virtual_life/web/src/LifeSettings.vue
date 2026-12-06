<script setup lang="ts">
import { computed, ref, usePluginHost, watch } from '@sakubot/ui'
import StateConditions from './StateConditions.vue'
import type { Conditions, LifeConfig, StateOption } from './types'

const props = defineProps<{ config: LifeConfig; catalog: StateOption[] }>()
const emit = defineEmits<{ saved: [] }>()
const host = usePluginHost()
const draft = ref<Omit<LifeConfig, keyof Conditions>>()
const conditions = ref<Conditions>()
const saved = ref('')
const savedConditions = ref('')
const saving = ref(false)
const error = ref('')
const configDirty = computed(() => !!draft.value && JSON.stringify(draft.value) !== saved.value)
const conditionsDirty = computed(() => !!conditions.value && JSON.stringify(conditions.value) !== savedConditions.value)
const dirty = computed(() => configDirty.value || conditionsDirty.value)

function editable(config: LifeConfig) {
  const { wake_mode, autonomous_enabled, main_idle_minutes, interval_min_minutes, interval_max_minutes, daily_limit,
    sleep_start, sleep_end, reflection_time, default_prompt,
    loneliness_rate, loneliness_relief, loneliness_threshold, loneliness_prompt,
    energy_cost, energy_recovery_per_hour } = config
  return { wake_mode, autonomous_enabled, main_idle_minutes, interval_min_minutes, interval_max_minutes, daily_limit,
    sleep_start, sleep_end, reflection_time, default_prompt,
    loneliness_rate, loneliness_relief, loneliness_threshold, loneliness_prompt,
    energy_cost, energy_recovery_per_hour }
}

watch(() => JSON.stringify(editable(props.config)), (next) => {
  if (!configDirty.value && !saving.value) {
    draft.value = JSON.parse(next)
    saved.value = next
  }
}, { immediate: true })

watch(() => JSON.stringify({
  state_conditions: props.config.state_conditions,
  condition_mode: props.config.condition_mode,
  unknown_state_policy: props.config.unknown_state_policy,
}), (next) => {
  if (!conditionsDirty.value && !saving.value) {
    conditions.value = JSON.parse(next)
    savedConditions.value = next
  }
}, { immediate: true })

async function save() {
  if (!draft.value || !conditions.value || !dirty.value || saving.value) return
  if (draft.value.interval_min_minutes > draft.value.interval_max_minutes) {
    error.value = '最小间隔不能大于最大间隔'
    return
  }
  if (conditionsDirty.value && conditions.value.state_conditions.some((rule) => !rule.state_id)) {
    error.value = '请选择条件中的状态'
    return
  }
  saving.value = true
  error.value = ''
  let updated = false
  try {
    if (configDirty.value) {
      const payload = JSON.stringify(draft.value)
      await host.api('config', JSON.parse(payload))
      saved.value = payload
      updated = true
    }
    if (conditionsDirty.value) {
      const payload = JSON.stringify(conditions.value)
      await host.api('conditions', JSON.parse(payload))
      savedConditions.value = payload
      updated = true
    }
    host.toast('已保存')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
    if (updated) emit('saved')
  }
}
</script>

<template>
  <form v-if="draft" class="settings-form" @submit.prevent="save">
    <fieldset :disabled="saving">
      <SCard>
        <template #header>
          <div class="section-head">
            <strong>自主活动</strong>
            <SSwitch v-model="draft.autonomous_enabled" label="启用自主活动" />
          </div>
        </template>
        <div class="fields">
          <label>
            <span>唤醒模式</span>
            <SSelect v-model="draft.wake_mode" aria-label="唤醒模式">
              <option value="virtual">虚拟唤醒</option>
              <option value="normal">普通唤醒</option>
            </SSelect>
          </label>
          <label>
            <span>每日上限</span>
            <SInput v-model.number="draft.daily_limit" type="number" min="1" max="48" step="any" required />
          </label>
          <label>
            <span>主会话结束后等待（分钟）</span>
            <SInput v-model.number="draft.main_idle_minutes" type="number" min="0" max="1440" step="any" required />
          </label>
          <label>
            <span>最小活动间隔（分钟）</span>
            <SInput v-model.number="draft.interval_min_minutes" type="number" min="1" max="1440" step="any" required />
          </label>
          <label>
            <span>最大活动间隔（分钟）</span>
            <SInput v-model.number="draft.interval_max_minutes" type="number" min="1" max="1440" step="any" required />
          </label>
          <label class="wide">
            <span>默认活动提示词</span>
            <STextarea v-model="draft.default_prompt" :rows="4" maxlength="4000" />
          </label>
        </div>
      </SCard>

      <SCard>
        <template #header><strong>每日时间（北京时间）</strong></template>
        <div class="fields">
          <label><span>睡眠开始</span><SInput v-model="draft.sleep_start" type="time" required /></label>
          <label><span>睡眠结束</span><SInput v-model="draft.sleep_end" type="time" required /></label>
          <label><span>每日反思</span><SInput v-model="draft.reflection_time" type="time" required /></label>
        </div>
      </SCard>

      <SCard v-if="draft.energy_cost != null || draft.energy_recovery_per_hour != null || draft.loneliness_rate != null ||
        draft.loneliness_relief != null || draft.loneliness_threshold != null || draft.loneliness_prompt != null">
        <template #header><strong>状态变化</strong></template>
        <div class="fields">
          <label v-if="draft.energy_cost != null">
            <span>每次活动精力消耗</span>
            <SInput v-model.number="draft.energy_cost" type="number" min="0" max="100" step="any" required />
          </label>
          <label v-if="draft.energy_recovery_per_hour != null">
            <span>每小时空闲恢复精力</span>
            <SInput v-model.number="draft.energy_recovery_per_hour" type="number" min="0" max="100" step="1" required />
          </label>
          <label v-if="draft.loneliness_rate != null">
            <span>孤独感每小时增长</span>
            <SInput v-model.number="draft.loneliness_rate" type="number" min="-100" max="100" step="any" required />
          </label>
          <label v-if="draft.loneliness_relief != null">
            <span>每次互动缓解孤独感</span>
            <SInput v-model.number="draft.loneliness_relief" type="number" min="0" max="100" step="any" required />
          </label>
          <label v-if="draft.loneliness_threshold != null">
            <span>孤独感提示阈值</span>
            <SInput v-model.number="draft.loneliness_threshold" type="number" min="0" max="100" step="1" required />
          </label>
          <label v-if="draft.loneliness_prompt != null" class="wide">
            <span>孤独感提示词</span>
            <STextarea v-model="draft.loneliness_prompt" :rows="3" maxlength="2000" placeholder="留空关闭提示" />
          </label>
        </div>
      </SCard>
      <StateConditions v-if="conditions" v-model="conditions" :catalog="catalog" :disabled="saving" />
    </fieldset>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <div class="floating-actions">
      <SButton type="submit" :variant="dirty ? 'primary' : 'default'" :disabled="!dirty" :loading="saving">保存</SButton>
    </div>
  </form>
</template>

<style scoped>
.settings-form { max-width: 820px; margin: 0 auto; }
fieldset { display: grid; gap: 16px; padding: 0; border: 0; margin: 0; min-width: 0; }
.section-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; }
label { display: grid; gap: 5px; font-size: 13px; }
.wide { grid-column: 1 / -1; }
.error { color: var(--negative); }
@media (max-width: 480px) { .fields { grid-template-columns: minmax(0, 1fr); } }
</style>
