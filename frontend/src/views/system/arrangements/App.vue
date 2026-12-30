<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { useSystemPanel } from '../panel-api'
import { UiIcon, UiModal } from '../panel-ui'
import SLevelSlider from '../../../components/ui/SLevelSlider.vue'
import SystemStateConditions from '../../../components/SystemStateConditions.vue'
import SourceBindings from '../../../components/events/SourceBindings.vue'
import { bindingChanges, editBinding, newExecutor, type Binding, type BindingChange } from '../../../components/events/types'
import { newDefinition, type Arrangement, type Catalog } from './types'

const panel = useSystemPanel('arrangements')
const catalog = ref<Catalog | null>(null), loading = ref(false), busy = ref(false), error = ref(''), query = ref('')
const draft = reactive(newDefinition()), editId = ref(''), editVersion = ref(0), editing = ref(false), limitedTime = ref(false)
const levels = ['极低', '低', '均等', '较高', '最高']
const warningReasons = new Set(['daily_limit', 'outside_window', 'outside_item_window', 'item_conditions'])
const unlimited = ref(false)
const conditionsOpen = ref(false), advancedMode = ref(false), simplePrompt = ref(''), simpleNotify = ref(true)
const overnight = computed(() => draft.start_time && draft.end_time && draft.end_time < draft.start_time)
const ownBindings = ref<Binding[]>([]), wildcardBindings = ref<Binding[]>([]), changes = ref<BindingChange[]>([])
const removing = ref<Arrangement | null>(null)
const reasons: Record<string, string> = { paused: '总开关已关闭', activity_cooldown: 'Agent 正在专注于手头的工作', outside_window: '主区间外', conditions: '全局条件未满足', disabled: '已停用', daily_limit: '今日次数已满', outside_item_window: '单项区间外', item_conditions: '单项条件未满足', no_candidates: '无符合条件的安排', triggered: '已触发' }
const rows = computed(() => (catalog.value?.items || []).filter(row => (row.data.name + row.id).toLowerCase().includes(query.value.toLowerCase())))
let alive = true, epoch = 0, timer: ReturnType<typeof setTimeout> | undefined, refreshing: Promise<void> | undefined
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))
const failure = (e: unknown) => e instanceof Error ? e.message : '操作失败'
const isSimpleBinding = (row: Binding | BindingChange) =>
  row.enabled !== false && row.target_kind === 'wake' && !(row.wake_details || '').trim()
const activeChanges = computed(() => changes.value.filter(row => row.action !== 'delete'))
const canUseSimple = computed(() =>
  (!editId.value && activeChanges.value.length === 0) ||
  (activeChanges.value.length === 1 && isSimpleBinding(activeChanges.value[0]!)))
const advancedLocked = computed(() => advancedMode.value && !canUseSimple.value)
function simpleBindingChange(): BindingChange {
  const base = activeChanges.value.length === 1 ? activeChanges.value[0]! : null
  if (base) {
    return { ...clone(base), action: 'save', name: base.id ? base.name : draft.name,
      target_kind: 'wake', enabled: true, prompt: simplePrompt.value, wake_details: '',
      send_result_to_source: simpleNotify.value }
  }
  return { action: 'save', ...newExecutor(), name: draft.name, target_kind: 'wake', enabled: true,
    prompt: simplePrompt.value, wake_details: '', send_result_to_source: simpleNotify.value }
}
function toggleAdvancedMode(value: boolean) {
  if (value === advancedMode.value) return
  if (!value && !canUseSimple.value) return
  if (value) {
    const active = activeChanges.value
    if (!editId.value && active.length === 0) {
      changes.value = [simpleBindingChange()]
    } else if (active.length === 1 && isSimpleBinding(active[0]!)) {
      active[0]!.prompt = simplePrompt.value
      active[0]!.send_result_to_source = simpleNotify.value
    }
  } else if (activeChanges.value.length === 1) {
    const row = activeChanges.value[0]!
    simplePrompt.value = row.prompt || ''
    simpleNotify.value = row.send_result_to_source !== false
  }
  advancedMode.value = value
}
async function load() {
  if (refreshing) return refreshing
  const revision = epoch
  loading.value = true
  refreshing = (async () => {
    try {
      const result = await panel.api<Catalog>('catalog')
      if (!alive || revision !== epoch) return
      catalog.value = result
    } catch (e) { if (alive && revision === epoch) error.value = failure(e) }
    finally { loading.value = false }
  })()
  try { await refreshing } finally { refreshing = undefined }
}
async function poll() {
  if (!busy.value) await load()
  if (alive) timer = setTimeout(poll, 5000)
}
async function mutate(operation: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''; epoch++
  try { await operation(); panel.toast('已保存') }
  catch (e) { error.value = failure(e); panel.toast(error.value, true) }
  finally { busy.value = false; await refreshing; if (alive) await load() }
}
function edit(row?: Arrangement) {
  Object.assign(draft, clone(row?.data || newDefinition()))
  editId.value = row?.id || ''; editVersion.value = row?.version || 0
  limitedTime.value = draft.start_time !== null
  draft.start_time ??= '09:00'
  draft.end_time ??= '23:00'
  unlimited.value = draft.daily_max === null
  draft.daily_max ??= 1
  conditionsOpen.value = draft.state_conditions.length > 0
  error.value = ''; editing.value = true
  const bindings = clone(row?.bindings || [])
  ownBindings.value = bindings; wildcardBindings.value = clone(row?.wildcard_bindings || [])
  changes.value = bindings.map(editBinding)
  const simpleCompatible = !row || (bindings.length === 1 && isSimpleBinding(bindings[0]!))
  advancedMode.value = !simpleCompatible
  simplePrompt.value = simpleCompatible && bindings[0] ? bindings[0].prompt || '' : ''
  simpleNotify.value = simpleCompatible && bindings[0] ? bindings[0].send_result_to_source !== false : true
}
async function saveItem() {
  await mutate(async () => {
    const bindings = advancedMode.value ? bindingChanges(changes.value) : [simpleBindingChange()]
    await panel.api('manage', { action: 'save', id: editId.value, bindings, definition: { ...clone(draft),
      daily_max: unlimited.value ? null : draft.daily_max,
      start_time: limitedTime.value ? draft.start_time || '09:00' : null,
      end_time: limitedTime.value ? draft.end_time || '23:00' : null },
      ...(editId.value ? { expected_version: editVersion.value } : {}) })
    editing.value = false
  })
}
async function toggleItem(row: Arrangement, enabled: boolean) {
  await mutate(async () => { await panel.api('manage', { action: 'save', id: row.id, expected_version: row.version, definition: { enabled } }) })
}
async function remove() {
  const row = removing.value
  if (!row) return
  await mutate(async () => { await panel.api('manage', { action: 'delete', id: row.id, expected_version: row.version }); removing.value = null })
}
onMounted(poll)
onUnmounted(() => { alive = false; epoch++; clearTimeout(timer) })
</script>

<template>
  <div class="arrangements-page">
    <p v-if="error && !editing && !removing" class="form-error" role="alert">{{ error }}</p>
    <div class="page-toolbar arrangement-toolbar">
      <div class="search-field">
        <UiIcon name="search" :size="17" />
        <SInput v-model="query" placeholder="搜索安排" aria-label="搜索安排" />
      </div>
      <div class="arrangement-toolbar-actions">
        <SButton class="icon-button" :disabled="loading || busy" aria-label="刷新安排" @click="load"><UiIcon name="refresh" :size="16" /></SButton>
      </div>
    </div>
    <div v-if="rows.length" class="plugin-grid">
      <section v-for="row in rows" :key="row.id" class="plugin-card arrangement-card">
        <div class="plugin-card-top">
          <span class="plugin-icon"><UiIcon name="clock" :size="26" /></span>
          <SSwitch :model-value="row.data.enabled" :disabled="busy" :label="'启用' + row.data.name" @update:model-value="toggleItem(row, $event)" />
        </div>
        <div class="plugin-name-row">
          <span
            class="plugin-state-dot"
            :class="row.eligible ? 'enabled' : warningReasons.has(row.reason) ? 'warning' : 'idle'"
            :title="row.eligible ? '可执行' : reasons[row.reason] || '不可执行'"
          ></span>
          <h2>{{ row.data.name }}</h2>
        </div>
        <dl class="arrangement-meta">
          <div><dt>抽中概率</dt><dd>{{ levels[row.data.priority - 1] }}</dd></div>
          <div><dt>今日次数</dt><dd>{{ row.today_count }} / {{ row.data.daily_max ?? '不限' }}</dd></div>
        </dl>
        <div class="plugin-card-bottom">
          <div class="plugin-actions">
            <SButton class="plugin-action" icon="settings" :disabled="busy" title="快捷配置" aria-label="快捷配置" @click="edit(row)" />
            <SButton class="plugin-action plugin-action-danger" icon="trash" :disabled="busy" title="删除" aria-label="删除" @click="removing = row; error = ''" />
          </div>
        </div>
      </section>
    </div>
    <SEmpty v-else label="暂无安排" />
  </div>
  <Teleport to="body"><div class="floating-actions"><SButton :disabled="busy || !catalog" variant="primary" @click="edit()"><UiIcon name="plus" :size="16" />新增安排</SButton></div></Teleport>
  <UiModal :open="editing" :title="editId ? '编辑安排' : '新增安排'" wide @close="!busy && (editing = false)">
    <SForm id="arrangement-item" :disabled="busy" @submit="saveItem">
      <div class="arrangement-fields">
        <div class="field-pair">
          <SFormItem label="名称" for="arrangement-name">
            <SInput id="arrangement-name" v-model="draft.name" placeholder="输入安排名称" required />
          </SFormItem>
          <SFormItem label="每日最多次数" for="arrangement-limit">
            <div class="limit-row">
              <SInput id="arrangement-limit" v-model.number="draft.daily_max" type="number" min="1" step="1" required :disabled="unlimited" />
              <label class="switch-label"><SSwitch v-model="unlimited" label="不限次数" />不限次数</label>
            </div>
          </SFormItem>
        </div>
        <section class="probability">
          <label for="arrangement-priority">抽中概率</label>
          <SLevelSlider id="arrangement-priority" v-model="draft.priority" :min="1" :max="levels.length"
            :aria-valuetext="levels[draft.priority - 1]" />
          <div class="level-labels">
            <button v-for="(name, i) in levels" :key="name" type="button" :aria-pressed="draft.priority === i + 1"
              @click="draft.priority = i + 1">{{ name }}</button>
          </div>
        </section>
        <section class="time-window">
          <label class="time-heading">
            <span><UiIcon name="clock" :size="16" />只在具体时间段触发</span>
            <SSwitch v-model="limitedTime" label="只在具体时间段触发" />
          </label>
          <div v-if="limitedTime" class="field-pair times">
            <SFormItem label="开始" for="arrangement-start"><SInput id="arrangement-start" v-model="draft.start_time" type="time" required /></SFormItem>
            <SFormItem for="arrangement-end">
              <template #label>结束 <span v-if="overnight" class="pill">次日</span></template>
              <SInput id="arrangement-end" v-model="draft.end_time" type="time" required />
            </SFormItem>
          </div>
        </section>
        <details :open="conditionsOpen" @toggle="conditionsOpen = ($event.target as HTMLDetailsElement).open">
          <summary>
            <UiIcon name="settings" :size="16" />高级触发条件
            <span v-if="draft.state_conditions.length" class="pill">{{ draft.state_conditions.length }}</span>
            <UiIcon class="arrow" name="right" :size="16" />
          </summary>
          <div class="rules" @invalid.capture="conditionsOpen = true">
            <SystemStateConditions v-model:rules="draft.state_conditions" v-model:mode="draft.condition_mode" :catalog="catalog?.states || []" :disabled="busy" />
          </div>
        </details>
      </div>
      <section v-if="!advancedMode" class="simple-executor">
        <SFormItem label="唤醒任务正文" for="arrangement-prompt">
          <STextarea id="arrangement-prompt" v-model="simplePrompt" :disabled="busy" :rows="4" required maxlength="50000" />
        </SFormItem>
        <label class="simple-notify">
          <SSwitch v-model="simpleNotify" :disabled="busy" label="打扰主人" />
          打扰主人
        </label>
      </section>
      <SourceBindings v-if="editing" v-show="advancedMode" v-model="changes" :bindings="ownBindings" :wildcard-bindings="wildcardBindings" :disabled="busy" />
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </SForm>
    <template #footer-left>
      <span class="advanced-setting">
        <SSwitch :model-value="advancedMode" :disabled="advancedLocked || busy" label="高级设置" @update:model-value="toggleAdvancedMode" />
        高级设置
      </span>
    </template>
    <template #footer><SButton :disabled="busy" @click="editing = false">取消</SButton><SButton variant="primary" type="submit" form="arrangement-item" :disabled="busy">保存</SButton></template>
  </UiModal>
  <UiModal :open="!!removing" title="删除安排" @close="!busy && (removing = null)"><strong>{{ removing?.data.name }}</strong><p>一并删除 {{ removing?.binding_count || 0 }} 个直接绑定</p><p v-if="error" class="form-error">{{ error }}</p><template #footer><SButton :disabled="busy" @click="removing = null">取消</SButton><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>

</template>

<style scoped>
.arrangements-page{display:grid;gap:18px;padding-bottom:70px}
.arrangement-toolbar{margin-bottom:0}.arrangement-toolbar-actions{display:flex;align-items:center;gap:8px}
.arrangement-card{display:flex;flex-direction:column}
.arrangement-card .plugin-card-bottom{margin-top:auto;padding-top:17px}
.arrangement-meta{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 14px;margin:18px 0 20px;font-size:12px}
.arrangement-meta div{min-width:0}
.arrangement-meta dt{color:var(--muted);font-size:10px;margin-bottom:3px}
.arrangement-meta dd{margin:0;color:var(--ink);overflow-wrap:anywhere}
.arrangement-fields { display:grid; gap:16px; color:var(--ink); font-size:13px; }
.simple-executor { display:grid; gap:14px; border-top:1px solid var(--border); padding-top:18px; margin-top:16px; color:var(--ink); font-size:13px; }
.simple-notify, .advanced-setting { display:inline-flex; align-items:center; gap:8px; font-size:13px; white-space:nowrap; }
.simple-notify { justify-self:start; cursor:pointer; }
.advanced-setting { font-size:12px; color:var(--ink); }
.field-pair { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; }
.limit-row, .switch-label, .time-heading, .time-heading span, summary { display:flex; align-items:center; gap:10px; }
.limit-row input { min-width:0; flex:1; }
.limit-row input:disabled { opacity:.5; }
.switch-label, .time-heading, summary { cursor:pointer; white-space:nowrap; }
.switch-label { font-size:12px; gap:8px; }
.probability, .time-window, details { border:1px solid var(--border); border-radius:14px; min-width:0; }
.probability { padding:14px 20px 10px; background:color-mix(in srgb,var(--accent) 5%,var(--surface)); }
.probability label, .time-heading, summary { font-weight:550; }
.level-labels { display:flex; justify-content:space-between; margin:0 -5px; }
.level-labels button { width:40px; padding:4px 0; font:inherit; font-size:12px; color:var(--muted); background:none; border:0; border-radius:9px; cursor:pointer; }
.level-labels button:hover, .level-labels button[aria-pressed=true], .pill { background:color-mix(in srgb,var(--accent) 12%,transparent); color:var(--accent); font-weight:600; }
.pill { font-size:11px; padding:1px 7px; border-radius:10px; }
.time-heading, summary { padding:0 16px; min-height:48px; }
.time-heading { justify-content:space-between; }
.times, .rules { padding:0 16px 16px; }
summary { list-style:none; margin-bottom:0; }
summary::-webkit-details-marker { display:none; }
.arrow { margin-left:auto; transition:transform var(--s-motion); }
details[open] .arrow { transform:rotate(90deg); }
@media(max-width:600px) {
  .arrangement-toolbar { align-items:stretch; flex-direction:column; }
  .arrangement-toolbar .search-field { max-width:none; }
  .arrangement-toolbar-actions { justify-content:flex-end; }
  .field-pair:not(.times) { grid-template-columns:minmax(0,1fr); }
  .times { gap:8px; }
  .times input { min-width:0; width:100%; }
}
</style>
