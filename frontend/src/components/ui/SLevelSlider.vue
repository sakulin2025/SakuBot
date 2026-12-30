<script setup lang="ts">
import { computed, ref, shallowReactive } from 'vue'

const props = withDefaults(defineProps<{
  modelValue: number
  min?: number
  max: number
  active?: boolean
}>(), { min: 0, active: true })
const emit = defineEmits<{ 'update:modelValue': [value: number] }>()
defineOptions({ inheritAttrs: false })
const slider = ref<HTMLInputElement>()
defineExpose({ slider })
const intensity = computed(() => (props.modelValue - props.min) / (props.max - props.min) * 6)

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

const bubbles = computed(() => props.active ? bubblePool.slice(0, bubbleCounts[Math.round(intensity.value)]) : [])
const trackStyle = computed(() => {
  const level = intensity.value
  const progress = Math.max(0, level - 1) / 5
  const startMix = Math.round(46 + progress * 34)
  const baseMix = Math.round(68 + progress * 32)
  const warmProgress = level > 3 ? (level - 3) / 3 : 0
  const warmMix = Math.round(warmProgress * 56)
  const start = `color-mix(in srgb, var(--accent) ${startMix}%, var(--surface))`
  const base = `color-mix(in srgb, var(--accent) ${baseMix}%, var(--surface))`
  return {
    '--frequency-progress': `${(level / 6) * 100}%`,
    '--bubble-duration': `${(5.6 - (level - 1) * 0.78) / 2}s`,
    '--frequency-start': start,
    '--frequency-base': base,
    '--frequency-warm-stop': warmMix ? '55%' : '100%',
    '--frequency-hot': warmMix
      ? `color-mix(in srgb, var(--negative) ${warmMix}%, var(--accent))`
      : base,
  }
})
</script>

<template>
    <div class="frequency-range" :style="trackStyle">
      <input
        ref="slider"
        v-bind="$attrs"
        type="range"
        :min="min"
        :max="max"
        step="1"
        :value="modelValue"
        @input="emit('update:modelValue', ($event.target as HTMLInputElement).valueAsNumber)"
      />
      <div class="frequency-track" aria-hidden="true">
        <div class="frequency-travel">
          <div class="frequency-fill" :class="{ empty: modelValue === min }">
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
</template>

<style scoped>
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
