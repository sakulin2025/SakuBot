<script setup lang="ts">
import { ref, watch, onUnmounted } from 'vue'
import { api, formatDate } from '../api'
import { consoleState, connected } from '../consoleState'
import { labels, statuses, activeTasks, type SystemTask } from '../systemOperations'

const rows = ref<SystemTask[]>([])
const more = ref(false)
const loading = ref(false)
const error = ref('')
let request: AbortController | undefined
async function load(append = false) {
  request?.abort()
  const { signal } = request = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const cursor = append ? '?before=' + rows.value.at(-1)?.seq : ''
    const page = await api<SystemTask[]>('system-tasks' + cursor, { signal })
    if (signal.aborted) return
    more.value = page.length > 50
    rows.value = [...(append ? rows.value : []), ...page.slice(0, 50)]
  } catch (e) {
    if (!signal.aborted) error.value = String(e)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch([connected, () => consoleState.systemTaskHistory], () => load(), { immediate: true })
onUnmounted(() => request?.abort())
</script>
<template>
  <SCard class="surface">
    <div v-for="task in [...activeTasks, ...rows.filter(row => !activeTasks.some(t => t.id === row.id))]"
      :key="task.id" class="task">
      <strong>{{ task.action === 'plugin.task' ? '' : labels[task.action] || task.action }} {{ task.title }}</strong>
      <span :class="{ failed: task.error }">{{ statuses[task.status] || task.status }}</span>
      <small>{{ task.requester }} · {{ formatDate(task.created) }}</small>
      <small v-if="task.progress !== null">{{ task.progress }}%</small>
      <progress v-if="task.status === 'running'" max="100" :value="task.progress ?? undefined" />
      <div v-if="task.stage || task.error" :class="{ failed: task.error }">{{ task.error || task.stage }}</div>
    </div>
    <span v-if="error" class="failed">{{ error }}</span>
    <SButton v-if="error" @click="load()">重试</SButton>
    <SButton v-else-if="more" :loading="loading" @click="load(true)">加载更多</SButton>
    <span v-else-if="!activeTasks.length && !rows.length">{{ loading ? '加载中…' : '暂无系统任务' }}</span>
  </SCard>
</template>
<style scoped>
.task { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 5px 12px; padding: 12px 0; overflow-wrap: anywhere; }
.task + .task { border-top: 1px solid var(--border); }
.task > span, .task > small:nth-child(4) { text-align: right; }
small, .task div { color: var(--muted); }
.task .failed, .failed { color: var(--negative); }
progress, .task div { grid-column: 1 / -1; width: 100%; font-size: 13px; accent-color: var(--accent); }
</style>
