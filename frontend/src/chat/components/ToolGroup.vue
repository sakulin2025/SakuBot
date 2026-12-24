<script setup lang="ts">
import { computed, ref } from 'vue'
import { useIntervalFn } from '@vueuse/core'
import { ChevronRight, CircleAlert, LoaderCircle, Wrench } from '@lucide/vue'
import type { ProcessEntry } from '../types'
import UiIcon from '../../components/UiIcon.vue'

const props = defineProps<{ entries: ProcessEntry[]; runId: string }>()
const emit = defineEmits<{ select: [runId: string, entry: ProcessEntry] }>()

const expanded = ref(false)
const now = ref(Date.now())
useIntervalFn(() => {
  now.value = Date.now()
}, 1000)

const runningCount = computed(
  () => props.entries.filter((entry) => entry.status === 'running' || entry.status === 'waiting').length,
)
const visibleEntries = computed(() =>
  expanded.value || props.entries.length <= 3 ? props.entries : props.entries.slice(-3),
)

function label(entry: ProcessEntry) {
  return entry.display?.label || entry.name || '工具调用'
}

function duration(entry: ProcessEntry) {
  const end = entry.finished ?? (isRunning(entry) ? now.value / 1000 : null)
  if (end == null || end - entry.at <= 10) return ''
  const seconds = Math.floor(end - entry.at)
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return (hours ? `${hours} 小时 ` : '') + (minutes ? `${minutes} 分 ` : '') + `${seconds % 60} 秒`
}

function isRunning(entry: ProcessEntry) {
  return entry.status === 'running' || entry.status === 'waiting'
}

function isFailed(entry: ProcessEntry) {
  return entry.status === 'failed' || entry.status === 'interrupted'
}
</script>

<template>
  <section class="tool-group">
    <div class="tool-group-head">
      <Wrench :size="14" />
      <strong>工具调用</strong>
      <span class="tool-summary">
        {{ entries.length }} 项<template v-if="runningCount"> · {{ runningCount }} 项执行中</template>
      </span>
      <LoaderCircle v-if="runningCount" class="spin tool-group-spinner" :size="14" />
      <button
        v-if="entries.length > 3"
        type="button"
        class="tool-toggle"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >
        {{ expanded ? '收起' : `展开全部（${entries.length}）` }}
      </button>
    </div>
    <div class="tool-list">
      <button
        v-for="entry in visibleEntries"
        :key="entry.key"
        type="button"
        class="tool-entry"
        @click="emit('select', runId, entry)"
      >
        <UiIcon class="tool-entry-icon" :name="entry.display?.icon || 'plugins'" :size="14" />
        <strong class="tool-entry-label" :class="{ 'is-running': isRunning(entry) }">
          {{ label(entry) }}
        </strong>
        <span v-if="isFailed(entry)" class="tool-badge">
          <CircleAlert :size="11" />
          {{ entry.status === 'failed' ? '失败' : '中断' }}
        </span>
        <span v-if="duration(entry)" class="tool-duration">{{ duration(entry) }}</span>
        <ChevronRight class="tool-entry-chevron" :size="14" />
      </button>
    </div>
  </section>
</template>
