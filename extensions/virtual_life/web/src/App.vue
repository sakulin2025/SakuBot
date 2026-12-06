<script setup lang="ts">
import { computed, formatDate, onMounted, onUnmounted, ref, usePluginHost, UiIcon } from '@sakubot/ui'
import LifePlans from './LifePlans.vue'
import LifeSettings from './LifeSettings.vue'
import type { LifeStatus, Mood } from './types'

const host = usePluginHost()
const tab = ref('overview')
const status = ref<LifeStatus>()
const error = ref('')
const fetching = ref(false)
const starting = ref(false)
let timer: ReturnType<typeof setInterval> | undefined
let pending: Promise<void> | undefined
let active = true
let revision = 0

const tabs = [
  { value: 'overview', label: '生活概览' },
  { value: 'plans', label: '生活计划' },
  { value: 'settings', label: '设置' },
]
const kinds: Record<string, string> = {
  free: '自由活动', reflection: '每日反思', schedule: '日程', rest: '休息', explore: '探索',
  create: '创作', review: '回顾',
}
const sources: Record<string, string> = { autonomous: '自主', manual: '手动', schedule: '日程', condition: '状态条件' }
const outcomes: Record<string, string> = {
  done: '完成', failed: '失败', cancelled: '已取消', legacy: '历史记录',
  reflected: '已反思', unreflected: '未反思',
}
const activities = computed(() => [...(status.value?.activities ?? [])].sort((a, b) => b.at - a.at))
const canStart = computed(() => status.value && !status.value.asleep && !status.value.pending && status.value.conditions_met)
const score = (value: number) => value.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
const describeMood = (mood: Mood | null) => mood ? `${mood.name} · ${score(mood.intensity)}` : '—'

function load() {
  if (!active) return
  if (pending) return pending
  const startedAt = revision
  fetching.value = true
  pending = host.api<LifeStatus>('dashboard')
    .then((current) => {
      if (active && startedAt === revision) {
        status.value = current
        error.value = ''
      }
    })
    .catch((e) => {
      if (active && startedAt === revision) error.value = e instanceof Error ? e.message : '加载失败'
    })
    .finally(() => {
      pending = undefined
      fetching.value = false
    })
  return pending
}

async function reloadAfterSave() {
  revision++
  await pending
  return load()
}

async function start() {
  if (starting.value || !canStart.value) return
  starting.value = true
  try {
    const result = await host.api<{ started: boolean; reason?: string }>('start', {})
    host.toast(result.started ? '已开始活动' : result.reason || '未开始活动', !result.started)
    await reloadAfterSave()
  } catch (e) {
    host.toast(e instanceof Error ? e.message : '开始活动失败', true)
  } finally {
    starting.value = false
  }
}

onMounted(() => {
  void load()
  timer = setInterval(() => { if (!document.hidden) void load() }, 5000)
})
onUnmounted(() => {
  active = false
  clearInterval(timer)
})
</script>

<template>
  <STabs v-model="tab" :items="tabs" />
  <p v-if="error" role="alert" class="error">{{ error }}</p>

  <main v-if="status">
    <div v-show="tab === 'overview'" class="overview">
      <div class="metrics" aria-label="当前状态">
        <SCard><span>精力</span><strong>{{ score(status.energy) }}</strong></SCard>
        <SCard><span>孤独感</span><strong>{{ score(status.loneliness) }}</strong></SCard>
        <SCard><span>情绪</span><strong>{{ describeMood(status.mood) }}</strong></SCard>
        <SCard>
          <span>今日自主活动</span>
          <strong>{{ status.today }} <small>/ {{ status.config.daily_limit }}</small></strong>
        </SCard>
      </div>

      <SCard>
        <template #header>
          <div class="section-head">
            <strong>生活日程</strong>
            <STag :label="status.pending ? '活动中' : status.asleep ? '睡眠中' : status.paused ? status.pause_reason : '清醒'" />
          </div>
        </template>
        <dl class="schedule">
          <div><dt>睡眠时段</dt><dd>{{ status.config.sleep_start }}–{{ status.config.sleep_end }}</dd></div>
          <div><dt>每日反思</dt><dd>{{ status.config.reflection_time }}</dd></div>
          <div><dt>下次活动</dt><dd>{{ status.config.autonomous_enabled ? formatDate(status.next_activity_at) : '已停用' }}</dd></div>
          <div v-if="status.paused && status.resume_at"><dt>自动活动恢复</dt><dd>{{ formatDate(status.resume_at) }}</dd></div>
          <div><dt>上次反思</dt><dd>{{ formatDate(status.last_reflection) }}</dd></div>
          <div><dt>状态条件</dt><dd>{{ status.conditions_met ? '满足' : '未满足' }}</dd></div>
          <div v-if="status.next_mood"><dt>待生效情绪</dt><dd>{{ describeMood(status.next_mood) }}</dd></div>
        </dl>
      </SCard>

      <SCard>
        <template #header><strong>活动记录</strong></template>
        <div v-if="activities.length" class="table-wrap">
          <STable>
            <thead><tr><th>时间</th><th>活动</th><th>来源</th><th>计划</th><th>结果</th></tr></thead>
            <tbody>
              <tr v-for="activity in activities" :key="activity.uid">
                <td>{{ formatDate(activity.at) }}</td>
                <td>{{ kinds[activity.kind] || activity.kind }}</td>
                <td>{{ sources[activity.source] || activity.source }}</td>
                <td>{{ activity.plan_title || '—' }}</td>
                <td><STag :label="outcomes[activity.outcome] || activity.outcome" /></td>
              </tr>
            </tbody>
          </STable>
        </div>
        <SEmpty v-else />
      </SCard>

      <div class="floating-actions">
        <SButton variant="primary" :loading="starting" :disabled="!canStart" @click="start">开始活动</SButton>
        <SButton :disabled="fetching" aria-label="刷新" @click="load"><UiIcon name="refresh" /></SButton>
      </div>
    </div>
    <LifePlans v-show="tab === 'plans'" :plans="status.plans" @saved="reloadAfterSave" />
    <LifeSettings v-show="tab === 'settings'" :config="status.config" :catalog="status.state_catalog" @saved="reloadAfterSave" />
  </main>
  <SEmpty v-else-if="!fetching" />
</template>

<style scoped>
main { padding: 20px 0 76px; }
.overview { display: grid; gap: 16px; }
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.metrics :deep(.s-card-body) { display: grid; gap: 8px; }
.metrics span, .metrics small, dt { color: var(--muted); font-size: 13px; }
.metrics strong { font-size: 20px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.section-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.schedule { display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr)); gap: 16px; margin: 0; }
dd { margin: 5px 0 0; font-weight: 600; }
.table-wrap { overflow-x: auto; }
main :deep(.floating-actions) { position: fixed; right: 26px; bottom: 25px; z-index: 10; display: flex; gap: 8px; }
.error { color: var(--negative); }
@media (max-width: 700px) {
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
