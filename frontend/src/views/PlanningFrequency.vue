<script setup lang="ts">
import { computed, nextTick, ref, shallowReactive } from 'vue'
import { useConsole } from '../stores/console'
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

const bubbleCounts = [0, 3, 6, 10, 15, 21, 28]
let nextBubbleId = 0

function randomBetween(min: number, max: number) {
  return min + Math.random() * (max - min)
}

function createBubble(initial = false) {
  const lifetime = randomBetween(0.94, 1.06)
  return {
    id: nextBubbleId++,
    style: {
      '--bubble-left': `${randomBetween(2, 98)}%`,
      '--bubble-top': `${randomBetween(12, 72)}%`,
      '--bubble-size': `${randomBetween(3, 8)}px`,
      '--bubble-lifetime': lifetime,
      '--bubble-delay': initial ? -Math.random() * lifetime : randomBetween(0.02, 0.28),
      '--bubble-start-x': `${randomBetween(8, 25)}px`,
      '--bubble-end-x': `${-randomBetween(26, 58)}px`,
      '--bubble-end-y': `${randomBetween(-10, 3)}px`,
      '--bubble-opacity': randomBetween(0.45, 0.85),
    },
  }
}

const bubblePool = shallowReactive(Array.from({ length: Math.max(...bubbleCounts) }, () => createBubble(true)))

function replaceBubble(index: number, id: number) {
  if (bubblePool[index].id === id) bubblePool[index] = createBubble()
}

const store = useConsole()
const schedule = computed(() => store.status?.arrangement_schedule)
const disabled = computed(() => !schedule.value || store.savingArrangementSchedule)
const expanded = ref(false)
const preview = ref<number | null>(null)
const slider = ref<HTMLInputElement>()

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
const bubbles = computed(() => expanded.value ? bubblePool.slice(0, bubbleCounts[position.value]) : [])
const trackStyle = computed(() => {
  const level = position.value
  const progress = presets.length > 1 ? Math.max(0, level - 1) / (presets.length - 1) : 0
  const startMix = Math.round(46 + progress * 34)
  const baseMix = Math.round(68 + progress * 32)
  const warmProgress = level > 3 ? (level - 3) / (presets.length - 3) : 0
  const warmMix = Math.round(warmProgress * 56)
  const start = `color-mix(in srgb, var(--accent) ${startMix}%, var(--surface))`
  const base = `color-mix(in srgb, var(--accent) ${baseMix}%, var(--surface))`
  return {
    '--frequency-progress': `${(level / presets.length) * 100}%`,
    '--bubble-duration': `${(5.6 - (level - 1) * 0.78) / 2}s`,
    '--frequency-start': start,
    '--frequency-base': base,
    '--frequency-warm-stop': warmMix ? '55%' : '100%',
    '--frequency-hot': warmMix
      ? `color-mix(in srgb, #e85c38 ${warmMix}%, var(--accent))`
      : base,
  }
})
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
  const restoreFocus = document.activeElement === slider.value
  preview.value = index
  try {
    await store.saveArrangementFrequency(preset ? { enabled: true, ...preset } : { enabled: false })
  } finally {
    preview.value = null
    if (restoreFocus) {
      await nextTick()
      if (document.activeElement === document.body) slider.value?.focus({ preventScroll: true })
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
    <div class="frequency-range" :style="trackStyle">
      <input
        id="planning-frequency"
        ref="slider"
        type="range"
        min="0"
        :max="presets.length"
        step="1"
        :value="position"
        aria-labelledby="planning-frequency-content-title"
        :aria-valuetext="valueText"
        :aria-describedby="highest ? 'planning-frequency-warning' : undefined"
        :disabled="disabled"
        @input="preview = sliderPosition($event)"
        @change="applyPreset(sliderPosition($event))"
        @click="applyPreset(sliderPosition($event))"
        @pointercancel="clearPreview"
        @blur="clearPreview"
      />
      <div class="frequency-track" aria-hidden="true">
        <div class="frequency-travel">
          <div class="frequency-fill" :class="{ empty: position === 0 }">
            <span
              v-for="(bubble, index) in bubbles"
              :key="bubble.id"
              class="frequency-bubble"
              :style="bubble.style"
              @animationend="replaceBubble(index, bubble.id)"
            />
          </div>
          <span class="frequency-thumb" />
        </div>
      </div>
    </div>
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
.frequency-range { --thumb-size: 30px; position: relative; height: 44px; margin-top: 2px; }
.frequency-range input {
  appearance: none;
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  z-index: 1;
  margin: 0;
  padding: 0;
  border: 0;
  opacity: 0;
  cursor: pointer;
}
.frequency-range input::-webkit-slider-thumb { appearance: none; width: var(--thumb-size); height: var(--thumb-size); }
.frequency-range input::-moz-range-thumb { width: var(--thumb-size); height: var(--thumb-size); border: 0; }
.frequency-range input:disabled { cursor: default; }
.frequency-track { position: absolute; inset-inline: 0; top: 50%; height: 28px; transform: translateY(-50%); border-radius: 99px; background: var(--control-track); pointer-events: none; }
.frequency-travel { position: absolute; inset-block: 0; inset-inline: calc(var(--thumb-size) / 2); }
.frequency-fill {
  position: absolute;
  inset-block: 0;
  left: calc(var(--thumb-size) / -2);
  width: calc(var(--frequency-progress) + var(--thumb-size) / 2);
  overflow: hidden;
  border-radius: 99px 0 0 99px;
  background: linear-gradient(
    105deg,
    var(--frequency-start) 0%,
    var(--frequency-base) var(--frequency-warm-stop),
    var(--frequency-hot) 100%
  );
  transition: width var(--s-motion);
}
.frequency-fill.empty { width: 0; }
.frequency-bubble {
  position: absolute;
  top: var(--bubble-top);
  left: var(--bubble-left);
  width: var(--bubble-size);
  height: var(--bubble-size);
  border: 1px solid color-mix(in srgb, var(--accent-contrast) 70%, transparent);
  border-radius: 50%;
  background: color-mix(in srgb, var(--accent-contrast) 20%, transparent);
  animation: frequency-drift calc(var(--bubble-duration) * var(--bubble-lifetime)) linear both;
  animation-delay: calc(var(--bubble-duration) * var(--bubble-delay));
}
@keyframes frequency-drift {
  from { opacity: 0; transform: translate(var(--bubble-start-x), 3px) scale(.7); }
  24%, 66% { opacity: var(--bubble-opacity); }
  to { opacity: 0; transform: translate(var(--bubble-end-x), var(--bubble-end-y)) scale(1.12); }
}
.frequency-thumb {
  position: absolute;
  left: var(--frequency-progress);
  top: 50%;
  width: var(--thumb-size);
  height: var(--thumb-size);
  transform: translate(-50%, -50%);
  border-radius: 50%;
  background: var(--slider-thumb);
  box-shadow: 0 1px 4px var(--shadow-color);
  transition: left var(--s-motion), box-shadow var(--s-motion);
}
.frequency-range input:focus-visible + .frequency-track .frequency-thumb { box-shadow: var(--s-ring); }
@media (prefers-reduced-motion: reduce) {
  .frequency-fill, .frequency-thumb { transition: none; }
  .frequency-bubble { display: none; }
}
</style>
