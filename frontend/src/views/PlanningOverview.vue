<script setup lang="ts">
import { request as callApi } from '../client'
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { api } from '../api'
import UiIcon from '../components/UiIcon.vue'
import { useConsole } from '../stores/console'
import type { LatestReleaseInfo } from '../types'
import PlanningFrequency from './PlanningFrequency.vue'

interface Condition {
  name: string
  status: string
  operator: 'eq' | 'ne'
  expected: unknown
  labels: Record<string, string>
}
interface Arrangement { id: string; name: string }
type TimelineItem =
  | { kind: 'timer'; id: string; name: string; at: number }
  | { kind: 'random'; id: string; at: number }
interface Overview {
  timezone: string
  status: 'running' | 'paused' | 'activity_cooldown' | 'outside_window' | 'conditions'
  condition: Condition | null
  items: TimelineItem[]
  arrangements: Arrangement[]
}
interface UpdateStatus {
  current: string
  current_runtime_version?: number
  latest: LatestReleaseInfo | null
  available: boolean
  ignored_version: string
}

const store = useConsole()
const snapshot = shallowRef<Overview>()
const failed = ref(false)
const update = ref<UpdateStatus | null>(null)
const ignoringUpdate = ref(false)
const now = ref(Date.now())
let clock: ReturnType<typeof setInterval>
let updateAbort: AbortController | undefined

const latestUpdate = computed(() => {
  const value = update.value
  return value?.available && value.latest ? value.latest : null
})
watch(() => store.status?.version, version => {
  if (version && version === update.value?.latest?.version) {
    update.value = null
    window.location.reload()
  }
})
const updateModeTag = computed(() => {
  const mode = latestUpdate.value?.update_mode
  if (mode === 'image_required') return { status: 'warning', label: '需更新镜像' }
  if (mode === 'incremental') return { status: 'enabled', label: '可增量更新' }
  return null
})

const installVersion = ref('')
const installing = ref(false)
async function installUpdate() {
  if (installing.value || !installVersion.value) return
  installing.value = true
  try {
    await callApi('post', '/api/v1/system-operations', { body: { action: 'system.update', payload: { version: installVersion.value } } })
    installVersion.value = ''
    store.toast('增量更新已提交')
  } catch (error) {
    store.toast(error instanceof Error ? error.message : '提交更新失败', true)
  } finally {
    installing.value = false
  }
}

async function ignoreUpdate() {
  const latest = update.value?.latest
  if (!latest || ignoringUpdate.value) return
  ignoringUpdate.value = true
  try {
    update.value = await api<UpdateStatus>('update-check/ignore', {
      method: 'POST',
      body: { version: latest.version },
    })
  } catch (error) {
    store.toast(error instanceof Error ? error.message : '忽略失败', true)
  } finally {
    ignoringUpdate.value = false
  }
}

const dateFormat = computed(() => new Intl.DateTimeFormat('zh-CN', {
  timeZone: snapshot.value?.timezone, month: 'long', day: 'numeric', weekday: 'long',
}))
const timeFormat = computed(() => new Intl.DateTimeFormat('zh-CN', {
  timeZone: snapshot.value?.timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}))
const greeting = computed(() => {
  const hour = Number(timeFormat.value.formatToParts(now.value).find(part => part.type === 'hour')?.value)
  if (hour < 5 || hour >= 18) return { text: '晚上好', icon: 'moon' }
  if (hour < 11) return { text: '早上好', icon: 'sun' }
  if (hour < 14) return { text: '中午好', icon: 'sun' }
  return { text: '下午好', icon: 'sun' }
})
const contextUsage = computed(() => {
  const percent = store.status?.main_context_usage?.percent
  return typeof percent === 'number' && Number.isFinite(percent)
    ? `上下文 ${Number(percent.toPrecision(2))}%`
    : '上下文 —'
})

function conditionText(condition: Condition | null) {
  if (!condition) return '自主规划条件未满足'
  if (condition.status === 'unavailable') return `当前${condition.name}不可用`
  if (condition.status !== 'valid') return `当前${condition.name}状态未知`

  const value = condition.expected
  const key = String(value)
  const label = Object.hasOwn(condition.labels, key) ? condition.labels[key]
    : typeof value === 'string' ? value || '空字符串' : JSON.stringify(value)
  return `当前${condition.name}${condition.operator === 'eq' ? '不为' : '为'}${label}`
}

const statusText = computed(() => {
  if (failed.value) return '暂时无法读取规划状态'
  const current = snapshot.value
  if (!current) return '正在读取规划状态'
  switch (current.status) {
    case 'paused': return '自主规划未启动'
    case 'activity_cooldown': return 'Agent 正在专注于手头的工作'
    case 'outside_window': return '当前不在自主规划时段'
    case 'conditions': return conditionText(current.condition)
    case 'running': return '自主规划运行中'
  }
})

function countdown(at: number) {
  const minutes = Math.ceil((at * 1000 - now.value) / 60_000)
  return minutes > 0 ? `${minutes} 分钟后开始` : '即将开始'
}

watch(() => store.status?.arrangement_schedule?.version, (_, __, onCleanup) => {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout>
  onCleanup(() => {
    controller.abort()
    clearTimeout(timer)
  })
  async function poll() {
    try {
      const result = await api<Overview>('planning/overview', { signal: controller.signal })
      if (controller.signal.aborted) return
      snapshot.value = result
      failed.value = false
    } catch {
      if (!controller.signal.aborted) failed.value = true
    } finally {
      if (!controller.signal.aborted) timer = setTimeout(poll, 5000)
    }
  }
  void poll()
}, { immediate: true })

onMounted(() => {
  clock = setInterval(() => { now.value = Date.now() }, 1000)
  updateAbort = new AbortController()
  const signal = updateAbort.signal
  void api<UpdateStatus>('update-check', { signal })
    .then((result) => { if (!signal.aborted) update.value = result })
    .catch(() => {})
})
onUnmounted(() => {
  clearInterval(clock)
  updateAbort?.abort()
})
</script>

<template>
  <div class="planning-overview">
    <slot name="initialization" />

    <section class="greeting" aria-labelledby="overview-greeting">
      <div class="greeting-main">
        <span class="greeting-icon"><UiIcon :name="greeting.icon" :size="26" /></span>
        <div class="greeting-copy">
          <h1 id="overview-greeting">{{ greeting.text }}</h1>
          <p class="planning-status" role="status">
            <span class="status-dot" :class="{ active: !failed && snapshot?.status === 'running' }" aria-hidden="true" />
            <span class="planning-status-text">{{ statusText }}</span>
          </p>
        </div>
      </div>
      <div class="greeting-divider" aria-hidden="true" />
      <div class="greeting-footer">
        <div class="greeting-meta">
          <span class="greeting-date">{{ dateFormat.format(now) }}</span>
          <span class="greeting-context" aria-label="主对话上下文占用">{{ contextUsage }}</span>
        </div>
        <a href="/chat" class="start-chat">
          <span class="start-chat-icon"><UiIcon name="chat" :size="16" /></span>
          <span>开始聊天</span>
          <span class="start-chat-arrow"><UiIcon name="arrow" :size="15" /></span>
        </a>
      </div>
    </section>

    <SDialog :open="!!installVersion" title="增量更新" @close="!installing && (installVersion = '')">
      确认更新到 v{{ installVersion }} 并重启 SakuBot？
      <template #footer>
        <SButton :disabled="installing" @click="installVersion = ''">取消</SButton>
        <SButton variant="primary" :loading="installing" @click="installUpdate">更新并重启</SButton>
      </template>
    </SDialog>
    <SCard v-if="latestUpdate" class="update-notice" aria-label="版本更新">
      <div class="update-notice-row">
        <div class="update-notice-copy">
          <span class="update-notice-icon"><UiIcon name="gitUpdate" :size="19" /></span>
          <strong>发现新版本 v{{ latestUpdate.version }}</strong>
          <STag v-if="updateModeTag" :status="updateModeTag.status" :label="updateModeTag.label" />
        </div>
        <div class="update-notice-actions">
          <SButton v-if="latestUpdate.update_mode === 'incremental'" size="small" variant="primary" @click="installVersion = latestUpdate.version">立即更新</SButton>
          <SButton size="small" :loading="ignoringUpdate" @click="ignoreUpdate">忽略此版本</SButton>
          <a
            class="button primary compact"
            :href="latestUpdate.url"
            target="_blank"
            rel="noopener noreferrer"
          >
            <UiIcon name="external" :size="14" />查看发行日志
          </a>
        </div>
      </div>
    </SCard>

    <PlanningFrequency />

    <SCard :loading="!snapshot && !failed" aria-labelledby="today-plans">
      <template #header>
        <h2 id="today-plans" class="planning-heading"><UiIcon name="tasks" />今日待办清单</h2>
      </template>
      <ol v-if="snapshot?.items.length" class="timeline">
        <li v-for="item in snapshot.items" :key="item.kind + ':' + item.id" class="timeline-row">
          <time class="timeline-time" :datetime="new Date(item.at * 1000).toISOString()">
            {{ timeFormat.format(item.at * 1000) }}
          </time>
          <span class="timeline-icon" :class="{ random: item.kind === 'random' }">
            <UiIcon :name="item.kind === 'random' ? 'star' : 'clock'" :size="17" />
          </span>
          <div class="timeline-label">
            <strong>{{ item.kind === 'random' ? '随机安排' : item.name }}</strong>
            <span v-if="item.kind === 'random'">{{ countdown(item.at) }}</span>
          </div>
        </li>
      </ol>
      <p v-else-if="snapshot" class="planning-empty">今天没有即将开始的待办</p>
      <p v-else-if="failed" class="planning-empty">暂时无法读取今日待办</p>
    </SCard>

    <SCard :loading="!snapshot && !failed" aria-labelledby="random-plans">
      <template #header>
        <h2 id="random-plans" class="planning-heading"><UiIcon name="star" />随机安排清单</h2>
      </template>
      <template #actions>
        <RouterLink :to="{ path: '/system/planning', query: { tab: 'arrangements' } }" class="planning-link">
          管理安排<UiIcon name="right" :size="14" />
        </RouterLink>
      </template>
      <ul v-if="snapshot?.arrangements.length" class="arrangement-list">
        <li v-for="item in snapshot.arrangements" :key="item.id" class="arrangement-item">
          <span class="arrangement-icon"><UiIcon name="check" :size="15" /></span>
          <span>{{ item.name }}</span>
        </li>
      </ul>
      <p v-else-if="snapshot" class="planning-empty">还没有启用的安排</p>
      <p v-else-if="failed" class="planning-empty">暂时无法读取随机安排</p>
    </SCard>
  </div>
</template>

<style scoped>
.planning-overview { display: grid; gap: 16px; margin-bottom: 20px; }
.greeting { display: grid; gap: 14px; padding: 21px 25px 18px; border: 1px solid var(--accent-border); border-radius: var(--s-radius); background: linear-gradient(110deg, var(--accent-soft), var(--surface)); }
.greeting-main { display: flex; align-items: center; gap: 16px; min-width: 0; }
.greeting-icon { display: grid; flex: 0 0 52px; height: 52px; place-items: center; border-radius: 15px; color: var(--accent); background: var(--surface); }
.greeting-copy { flex: 1 1 auto; min-width: 0; }
.greeting h1 { margin: 0; font-size: 25px; font-weight: 700; line-height: 1.25; }
.greeting-divider { height: 1px; background: color-mix(in srgb, var(--border) 78%, transparent); }
.greeting-footer { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; min-width: 0; }
.greeting-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 3px 12px; color: var(--muted); font-size: 13px; line-height: 1.3; }
.greeting-context { font-variant-numeric: tabular-nums; }
.start-chat { position: relative; display: inline-flex; align-items: center; gap: 7px; height: 38px; padding: 0 7px 0 8px; border: 1px solid color-mix(in srgb, var(--accent) 70%, var(--surface)); border-radius: 999px; overflow: hidden; isolation: isolate; background: linear-gradient(110deg, var(--accent), var(--accent-hover), var(--accent)); background-size: 220% 100%; color: var(--accent-contrast); text-decoration: none; font-size: 13px; font-weight: 650; white-space: nowrap; box-shadow: 0 7px 20px color-mix(in srgb, var(--accent) 34%, transparent), inset 0 1px 0 color-mix(in srgb, #fff 30%, transparent); animation: start-chat-glow 3.4s ease-in-out infinite, start-chat-flow 7s ease-in-out infinite; transition: transform var(--s-motion), box-shadow var(--s-motion); }
.start-chat::after { content: ''; position: absolute; inset: -40% auto -40% -35%; z-index: -1; width: 38%; background: linear-gradient(105deg, transparent, color-mix(in srgb, #fff 58%, transparent), transparent); transform: skewX(-18deg); animation: start-chat-sheen 4.2s ease-in-out infinite; pointer-events: none; }
.start-chat:hover { transform: translateY(-2px); filter: brightness(1.07) saturate(1.06); }
.start-chat:active { transform: translateY(0) scale(0.98); }
.start-chat:focus-visible { outline: 3px solid var(--focus-ring); outline-offset: 2px; }
.start-chat-icon { display: grid; width: 26px; height: 26px; place-items: center; border-radius: 50%; background: color-mix(in srgb, var(--accent-contrast) 16%, transparent); animation: start-chat-bob 3.4s ease-in-out infinite; }
.start-chat-arrow { display: grid; place-items: center; transition: transform var(--s-spring); }
.start-chat:hover .start-chat-arrow { transform: translateX(3px); }
@keyframes start-chat-flow { 0%, 100% { background-position: 0% 50%; } 50% { background-position: 100% 50%; } }
@keyframes start-chat-bob { 0%, 100% { transform: translateY(0) rotate(0); } 45% { transform: translateY(-1.5px) rotate(-5deg); } 55% { transform: translateY(-1.5px) rotate(5deg); } }
@keyframes start-chat-sheen { 0%, 55% { left: -45%; } 85%, 100% { left: 125%; } }
@keyframes start-chat-glow { 0%, 100% { box-shadow: 0 7px 20px color-mix(in srgb, var(--accent) 28%, transparent), inset 0 1px 0 color-mix(in srgb, #fff 30%, transparent); } 50% { box-shadow: 0 9px 28px color-mix(in srgb, var(--accent) 52%, transparent), inset 0 1px 0 color-mix(in srgb, #fff 38%, transparent); } }
.update-notice { border-color: var(--accent-border); background: linear-gradient(110deg, var(--accent-soft), var(--surface)); }
.update-notice-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-width: 0; padding: 12px 18px; }
.update-notice-copy { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; min-width: 0; }
.update-notice-copy strong { font-size: 14px; }
.update-notice-icon { display: grid; flex-shrink: 0; width: 32px; height: 32px; place-items: center; border-radius: 10px; color: var(--accent); background: var(--surface); }
.update-notice-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.update-notice-actions a { text-decoration: none; }
.planning-status { display: flex; align-items: baseline; gap: 7px; margin: 7px 0 0; color: var(--muted); font-size: 13px; }
.planning-status-text { min-width: 0; overflow-wrap: anywhere; }
.status-dot { flex: 0 0 7px; height: 7px; margin-bottom: 1px; border-radius: 50%; background: var(--muted); }
.status-dot.active { background: var(--positive); }
.planning-heading { display: flex; align-items: center; gap: 8px; margin: 0; font-size: 15px; }
.planning-heading :deep(svg) { color: var(--accent); }
.planning-link { display: inline-flex; align-items: center; gap: 3px; color: var(--accent); text-decoration: none; font-size: 12px; white-space: nowrap; }
.planning-link:hover { text-decoration: underline; }
.timeline, .arrangement-list { list-style: none; margin: 0; padding: 5px 20px; }
.timeline-row { display: grid; grid-template-columns: 52px 34px minmax(0, 1fr); align-items: center; gap: 12px; min-height: 57px; padding: 8px 0; }
.timeline-row + .timeline-row { border-top: 1px solid var(--border); }
.timeline-time { font-size: 14px; font-weight: 600; font-variant-numeric: tabular-nums; }
.timeline-icon, .arrangement-icon { display: grid; width: 34px; height: 34px; place-items: center; border-radius: 10px; color: var(--muted); background: var(--surface-alt); }
.timeline-icon.random, .arrangement-icon { color: var(--accent); background: var(--accent-soft); }
.timeline-label { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; overflow-wrap: anywhere; }
.timeline-label strong, .arrangement-item { font-size: 14px; font-weight: 550; }
.timeline-label span, .planning-empty { color: var(--muted); font-size: 13px; }
.arrangement-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: 9px; padding-block: 14px; }
.arrangement-item { display: flex; align-items: center; gap: 9px; min-width: 0; padding: 7px 10px; border: 1px solid var(--border); border-radius: 10px; overflow-wrap: anywhere; }
.arrangement-icon { width: 26px; height: 26px; border-radius: 8px; flex-shrink: 0; }
.planning-empty { margin: 0; padding: 22px 20px; }
@media (max-width: 550px) {
  .greeting { gap: 12px; padding: 16px; }
  .greeting-main { gap: 13px; }
  .greeting-icon { flex-basis: 42px; height: 42px; border-radius: 12px; }
  .greeting h1 { font-size: 21px; }
  .greeting-footer { gap: 10px; }
  .greeting-meta { flex: 1 1 auto; min-width: 0; gap: 2px 10px; font-size: 12px; }
  .update-notice-row { align-items: flex-start; flex-direction: column; padding: 12px 14px; }
  .start-chat { flex: 0 0 auto; height: 36px; }
  .timeline-row { grid-template-columns: 43px 32px minmax(0, 1fr); gap: 8px; }
  .timeline, .arrangement-list { padding-inline: 16px; }
}
@media (prefers-reduced-motion: reduce) {
  .start-chat, .start-chat::after, .start-chat-icon { animation: none; }
  .start-chat::after { display: none; }
}
</style>
