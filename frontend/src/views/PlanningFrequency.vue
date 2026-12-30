<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { useConsole } from '../stores/console'
import SLevelSlider from '../components/ui/SLevelSlider.vue'
import OverviewDisclosure from './OverviewDisclosure.vue'

const presets = [
  { interval_minutes: 360, jitter_minutes: 30 },
  { interval_minutes: 180, jitter_minutes: 20 },
  { interval_minutes: 120, jitter_minutes: 20 },
  { interval_minutes: 60, jitter_minutes: 15 },
  { interval_minutes: 30, jitter_minutes: 15 },
  { interval_minutes: 15, jitter_minutes: 10 },
]
const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })

function duration(minutes: number) {
  if (minutes >= 60 && minutes % 60 === 0) return `${numberFormat.format(minutes / 60)} 小时`
  return `${numberFormat.format(minutes)} 分钟`
}

const store = useConsole()
const schedule = computed(() => store.status?.arrangement_schedule)
const disabled = computed(() => !schedule.value || store.savingArrangementSchedule)
const expanded = ref(false)
const preview = ref<number | null>(null)
const slider = ref<InstanceType<typeof SLevelSlider>>()

const exactPreset = computed(() => {
  const current = schedule.value
  if (!current) return null
  if (!current.enabled) return 0
  const index = presets.findIndex(preset => preset.interval_minutes === current.interval_minutes
    && preset.jitter_minutes === current.jitter_minutes)
  return index < 0 ? null : index + 1
})

const nearestPreset = computed(() => {
  const current = schedule.value
  if (!current?.enabled) return 0
  let closest = 1
  let difference = Infinity
  for (const [index, preset] of presets.entries()) {
    const distance = Math.abs(current.interval_minutes - preset.interval_minutes)
    if (distance < difference) {
      closest = index + 1
      difference = distance
    }
  }
  return closest
})

const position = computed(() => preview.value ?? nearestPreset.value)
const highest = computed(() => position.value === presets.length)
const valueText = computed(() => {
  const current = schedule.value
  if (!current) return '正在读取'
  if (position.value === 0) return '关闭自主规划'
  const { interval_minutes, jitter_minutes } = preview.value === null ? current : presets[position.value - 1]
  return `${duration(interval_minutes)} 波动 ${numberFormat.format(jitter_minutes)} 分钟`
})
const title = computed(() => {
  const current = schedule.value
  if (expanded.value || !current) return '规划频率'
  if (!current.enabled) return '自主规划已关闭'
  return `每 ${duration(current.interval_minutes)}规划一次`
})

function sliderPosition(event: Event) {
  return (event.currentTarget as HTMLInputElement).valueAsNumber
}

function clearPreview() {
  if (!store.savingArrangementSchedule) preview.value = null
}

async function applyPreset(index: number) {
  if (disabled.value) return
  if (exactPreset.value === index) {
    clearPreview()
    return
  }
  const preset = presets[index - 1]
  const restoreFocus = document.activeElement === slider.value?.slider
  preview.value = index
  try {
    await store.saveArrangementFrequency(preset ? { enabled: true, ...preset } : { enabled: false })
  } finally {
    preview.value = null
    if (restoreFocus) {
      await nextTick()
      if (document.activeElement === document.body) slider.value?.slider?.focus({ preventScroll: true })
    }
  }
}
</script>

<template>
  <OverviewDisclosure
    v-model="expanded"
    class="frequency-panel"
    :title="title"
    icon="clock"
    label="规划频率"
    content-id="planning-frequency-content"
    :aria-busy="store.savingArrangementSchedule || undefined"
  >
    <SLevelSlider
      id="planning-frequency"
      ref="slider"
      :model-value="position"
      :active="expanded"
      :max="presets.length"
      aria-labelledby="planning-frequency-content-title"
      :aria-valuetext="valueText"
      :aria-describedby="highest ? 'planning-frequency-warning' : undefined"
      :disabled="disabled"
      @update:model-value="preview = $event"
      @change="applyPreset(sliderPosition($event))"
      @click="applyPreset(sliderPosition($event))"
      @pointercancel="clearPreview"
      @blur="clearPreview"
    />
    <div class="frequency-details">
      <span class="frequency-value">{{ valueText }}</span>
      <span v-if="highest" id="planning-frequency-warning" class="frequency-warning">额度使用量较大</span>
    </div>
  </OverviewDisclosure>
</template>

<style scoped>
.frequency-details { display: flex; justify-content: space-between; align-items: baseline; gap: 8px 12px; margin-top: 2px; }
.frequency-value { color: var(--accent); font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.frequency-warning { color: var(--warning); font-size: 12px; white-space: nowrap; }
</style>
