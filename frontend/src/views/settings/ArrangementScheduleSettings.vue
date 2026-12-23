<script setup lang="ts">
import { computed, onMounted, reactive, ref, shallowRef } from 'vue'
import { ApiError } from '../../api'
import SystemStateConditions from '../../components/SystemStateConditions.vue'
import { useSystemPanel } from '../system/panel-api'
import { newConfiguration, type Catalog, type Configuration, type StateOption } from '../system/arrangements/types'
import { settingsChanges, useSettingsSave } from './auto-save'

const panel = useSystemPanel('arrangements')
const { register, saveNow } = useSettingsSave()
const draft = reactive(newConfiguration())
const saved = shallowRef<Catalog['config']>()
const states = ref<StateOption[]>([])
const loading = ref(true)
const loadError = ref('')
let writeVersion = 0

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))
function patch() {
  if (!saved.value) return null
  const changes = settingsChanges(clone(draft), saved.value.data)
  return Object.keys(changes).length ? changes : null
}

function apply(next: Catalog['config'], submitted?: Partial<Configuration>) {
  if (saved.value) {
    const current = clone(draft)
    const changes = settingsChanges(next.data, current)
    const pending = settingsChanges(current, { ...saved.value.data, ...submitted })
    for (const key of Object.keys(pending) as (keyof Configuration)[]) delete changes[key]
    Object.assign(draft, clone(changes))
  } else {
    Object.assign(draft, clone(next.data))
  }
  saved.value = next
  writeVersion = next.version
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [result, catalog] = await Promise.all([
      panel.api<Catalog['config']>('config'),
      panel.coreApi<{ items: StateOption[] }>('system-states'),
    ])
    states.value = catalog.items
    apply(result)
  } catch (exc) {
    loadError.value = exc instanceof Error ? exc.message : '安排调度设置加载失败'
  } finally {
    loading.value = false
  }
}

const validInterval = computed(() => Number.isFinite(draft.interval_minutes) && draft.interval_minutes > 0
  && Number.isFinite(draft.jitter_minutes) && draft.jitter_minutes >= 0 && draft.jitter_minutes < draft.interval_minutes)
const formatter = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })
const randomInterval = computed(() => validInterval.value
  ? [draft.interval_minutes - draft.jitter_minutes, draft.interval_minutes + draft.jitter_minutes]
      .map(value => formatter.format(value)).join('～')
  : '—')

register(patch, async (changes) => {
  const previous = saved.value
  if (!previous) return
  const save = (version: number) => panel.api<Catalog['config']>('config', {
    action: 'save', definition: changes, expected_version: version,
  })
  try {
    apply(await save(writeVersion), changes)
  } catch (exc) {
    if (!(exc instanceof ApiError) || exc.status !== 409) throw exc
    const latest = await panel.api<Catalog['config']>('config')
    const remaining = settingsChanges({ ...latest.data, ...changes }, latest.data)
    if (!Object.keys(remaining).length) {
      apply(latest, changes)
      return
    }
    const externalChanges = settingsChanges(latest.data, previous.data)
    if (Object.keys(remaining).every(key => !(key in externalChanges))) {
      apply(await save(latest.version), changes)
      return
    }
    writeVersion = latest.version
    throw new Error('安排调度已在其他位置更新，请核对后点击保存设置重试')
  }
}, () => {
  if (!validInterval.value) return '轮询间隔须为正数，波动范围须为非负数且小于间隔'
  if (!draft.start_time || !draft.end_time || !draft.timezone.trim()) return '请填写主区间和时区'
  if (document.querySelector('#arrangement-schedule-settings :invalid')) return '请检查安排调度的状态条件'
  return ''
})

onMounted(load)
</script>

<template>
  <section>
    <SCard title="安排调度" :loading="loading">
      <SForm v-if="saved" id="arrangement-schedule-settings" class="form-body" @submit="saveNow">
        <div class="form-row">
          <SFormItem label="主区间开始" for="arrangement-start">
            <SInput id="arrangement-start" v-model="draft.start_time" type="time" required />
          </SFormItem>
          <SFormItem label="主区间结束" for="arrangement-end">
            <SInput id="arrangement-end" v-model="draft.end_time" type="time" required />
          </SFormItem>
        </div>
        <SFormItem label="时区" for="arrangement-timezone">
          <SInput id="arrangement-timezone" v-model="draft.timezone" required />
        </SFormItem>
        <div class="form-row">
          <SFormItem label="轮询间隔（分钟）" for="arrangement-interval">
            <SInput id="arrangement-interval" v-model.number="draft.interval_minutes" type="number" min="0" step="any" required />
          </SFormItem>
          <SFormItem label="波动范围（±分钟）" for="arrangement-jitter">
            <SInput id="arrangement-jitter" v-model.number="draft.jitter_minutes" type="number" min="0" step="any" required />
          </SFormItem>
        </div>
        <SFormItem label="随机区间（分钟）">{{ randomInterval }}</SFormItem>
        <SFormItem label="全局状态条件">
          <SystemStateConditions v-model:rules="draft.state_conditions" v-model:mode="draft.condition_mode" :catalog="states" />
        </SFormItem>
      </SForm>
      <div v-else-if="loadError" class="form-body">
        <span class="save-error" role="alert">{{ loadError }}</span>
        <SButton type="button" icon="refresh" @click="load">重新加载</SButton>
      </div>
    </SCard>
  </section>
</template>

<style scoped>
.save-error { color: var(--negative); }
</style>
