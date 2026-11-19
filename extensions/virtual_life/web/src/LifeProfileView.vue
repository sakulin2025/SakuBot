<script setup lang="ts">
import { computed, formatDate, ref, usePluginHost, watch } from '@sakubot/ui'

const fields = {
  traits: '性格特征',
  interests: '兴趣',
  goals: '目标',
} as const
type ProfileField = keyof typeof fields
type Initialization = { state: string; reason?: string; at?: number }
type LifeProfile = Record<ProfileField, string[]> & {
  locked: Record<ProfileField, boolean>
  group_revisions: Record<ProfileField, number>
  initialized: boolean
  source: string
  updated_at?: number
  initialization: Initialization
}

const props = defineProps<{ data: LifeProfile }>()
const emit = defineEmits<{ updated: [profile: LifeProfile] }>()
const host = usePluginHost()
const groups = Object.keys(fields) as ProfileField[]
const draft = ref<Record<ProfileField, string>>({ traits: '', interests: '', goals: '' })
const savingGroup = ref<ProfileField>()
const starting = ref(false)
const error = ref('')
const initializing = computed(() =>
  starting.value || ['pending', 'running'].includes(props.data.initialization.state),
)
const allLocked = computed(() => groups.every((group) => props.data.locked[group]))
const statusLabels: Record<string, string> = {
  idle: '待初始化', pending: '等待初始化', running: '初始化中',
  done: '已初始化', failed: '初始化失败',
}
const sourceLabels: Record<string, string> = {
  manual: '手动', agent: '智能体', persona: '主人格', random: '随机生成', mixed: '智能体与随机生成',
}
const profileStatus = computed(() => {
  const state = props.data.initialization.state
  if (state === 'pending' || state === 'running' || state === 'failed') return statusLabels[state]
  return props.data.initialized ? '已初始化' : '待初始化'
})

watch(() => props.data, (next, previous) => {
  for (const group of groups) {
    if (!previous || next.locked[group] || draft.value[group] === previous[group].join('\n')) {
      draft.value[group] = next[group].join('\n')
    }
  }
}, { immediate: true })

function entries(value: string) {
  return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
}

async function toggleLock(group: ProfileField) {
  if (savingGroup.value || starting.value) return
  const locked = !props.data.locked[group]
  const items = entries(draft.value[group])
  if (locked && !items.length) return
  savingGroup.value = group
  error.value = ''
  try {
    const result = await host.api<LifeProfile>('profile/lock', {
      group,
      locked,
      revision: props.data.group_revisions[group],
      ...(locked ? { items } : {}),
    })
    draft.value[group] = result[group].join('\n')
    emit('updated', result)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '锁定状态更新失败'
  } finally {
    savingGroup.value = undefined
  }
}

async function initialize() {
  if (allLocked.value || initializing.value || savingGroup.value) return
  starting.value = true
  error.value = ''
  const unlocked = groups.filter((group) => !props.data.locked[group])
  try {
    const result = await host.api<LifeProfile>('profile/initialize', {})
    for (const group of unlocked) draft.value[group] = result[group].join('\n')
    emit('updated', result)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '初始化失败'
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <SCard class="profile-card">
    <template #header>
      <div class="profile-header">
        <div class="profile-title">
          <strong>性格与目标</strong>
          <STag :label="profileStatus" />
        </div>
        <SButton type="button" variant="primary" :disabled="allLocked || !!savingGroup"
                 :loading="initializing" @click="initialize">初始化</SButton>
      </div>
    </template>
    <div class="profile-fields">
      <div v-for="group in groups" :key="group" class="profile-field">
        <div class="profile-header">
          <label :for="'profile-' + group">{{ fields[group] }}</label>
          <SButton type="button" size="small" :loading="savingGroup === group"
                   :disabled="starting || !!savingGroup || (!data.locked[group] && !entries(draft[group]).length)"
                   :aria-label="(data.locked[group] ? '解锁' : '锁定') + fields[group]"
                   @click="toggleLock(group)">{{ data.locked[group] ? '解锁' : '锁定' }}</SButton>
        </div>
        <STextarea :id="'profile-' + group" v-model="draft[group]" :rows="5" placeholder="每行一项"
                   :disabled="data.locked[group] || starting || savingGroup === group" />
      </div>
    </div>
    <div v-if="data.source || data.updated_at || data.initialization.at" class="metadata">
      <span v-if="data.source">来源 · {{ sourceLabels[data.source] || data.source }}</span>
      <span v-if="data.updated_at">更新时间 · {{ formatDate(data.updated_at) }}</span>
      <span v-else-if="data.initialization.at">初始化时间 · {{ formatDate(data.initialization.at) }}</span>
    </div>
    <p v-if="data.initialization.reason" :class="{ error: data.initialization.state === 'failed' }">
      {{ data.initialization.reason }}
    </p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </SCard>
</template>

<style scoped>
.profile-card { margin: 20px 0; }
.profile-header, .profile-title, .metadata { display: flex; align-items: center; gap: 12px; }
.profile-header { justify-content: space-between; flex-wrap: wrap; }
.profile-fields { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.profile-field { display: grid; align-content: start; gap: 6px; font-size: 13px; }
.metadata { flex-wrap: wrap; margin-top: 16px; color: var(--muted); font-size: 13px; }
.error { color: var(--negative); }
@media (max-width: 900px) { .profile-fields { grid-template-columns: 1fr; } }
</style>
