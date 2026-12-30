<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { useSystemPanel } from '../panel-api'
import { formatDate, UiIcon, UiModal } from '../panel-ui'
import SLevelSlider from '../../../components/ui/SLevelSlider.vue'
import SystemStateConditions from '../../../components/SystemStateConditions.vue'
import SourceBindings from '../../../components/events/SourceBindings.vue'
import { bindingChanges, executorSummary, type Binding, type BindingChange } from '../../../components/events/types'
import { newDefinition, type Arrangement, type Catalog, type Round } from './types'

const panel = useSystemPanel('arrangements')
const catalog = ref<Catalog | null>(null), loading = ref(false), busy = ref(false), error = ref(''), query = ref('')
const draft = reactive(newDefinition()), editId = ref(''), editVersion = ref(0), editing = ref(false), limitedTime = ref(false)
const levels = ['极低', '低', '均等', '较高', '最高']
const unlimited = ref(false)
const advanced = ref(false)
const overnight = computed(() => draft.start_time && draft.end_time && draft.end_time < draft.start_time)
const ownBindings = ref<Binding[]>([]), wildcardBindings = ref<Binding[]>([]), changes = ref<BindingChange[]>([])
const removing = ref<Arrangement | null>(null), historyOpen = ref(false), historyId = ref(''), historyRows = ref<Round[]>([]), historyBefore = ref<number | null>(null), historyLoading = ref(false)
const reasons: Record<string, string> = { paused: '总开关已关闭', activity_cooldown: 'Agent 正在专注于手头的工作', outside_window: '主区间外', conditions: '全局条件未满足', disabled: '已停用', daily_limit: '今日次数已满', outside_item_window: '单项区间外', item_conditions: '单项条件未满足', no_candidates: '无符合条件的安排', triggered: '已触发' }
const delivery: Record<string, string> = { none: '—', pending: '待投递', delivered: '已投递' }
const rows = computed(() => (catalog.value?.items || []).filter(row => (row.data.name + row.id).toLowerCase().includes(query.value.toLowerCase())))
const last = computed(() => catalog.value?.config.last_result)
let alive = true, epoch = 0, timer: ReturnType<typeof setTimeout> | undefined, refreshing: Promise<void> | undefined
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))
const failure = (e: unknown) => e instanceof Error ? e.message : '操作失败'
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
  advanced.value = draft.state_conditions.length > 0
  error.value = ''; editing.value = true
  ownBindings.value = clone(row?.bindings || []); wildcardBindings.value = clone(row?.wildcard_bindings || []); changes.value = []
}
async function saveItem() {
  await mutate(async () => {
    await panel.api('manage', { action: 'save', id: editId.value, bindings: bindingChanges(changes.value), definition: { ...clone(draft),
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
async function history(id?: string, more = false) {
  if (historyLoading.value) return
  if (!more) { historyId.value = id || ''; historyRows.value = []; historyBefore.value = null; historyOpen.value = true }
  historyLoading.value = true
  try {
    const result = await panel.api<{items: Round[]; next_before: number | null}>('manage', { action: 'history', id: historyId.value, ...(more ? { before: historyBefore.value } : {}) })
    if (alive) { historyRows.value = more ? [...historyRows.value, ...result.items] : result.items; historyBefore.value = result.next_before }
  } catch (e) { if (alive) { error.value = failure(e); panel.toast(error.value, true) } }
  finally { historyLoading.value = false }
}
onMounted(poll)
onUnmounted(() => { alive = false; epoch++; clearTimeout(timer) })
</script>

<template>
  <div class="arrangements-page">
    <p v-if="error && !editing && !removing" class="form-error" role="alert">{{ error }}</p>
    <SCard v-if="catalog" title="调度状态">
      <template #actions>
        <SButton type="button" @click="panel.navigate('/settings?tab=conversation')">调度设置</SButton>
      </template>
      <div class="clock-status">
        <span>下次轮询 <strong>{{ catalog.config.next_at ? formatDate(catalog.config.next_at) : '—' }}</strong></span>
        <span>{{ reasons[catalog.reason] || '可参与抽选' }}</span>
        <span v-if="last?.at">上轮 {{ formatDate(last.at) }} · {{ reasons[last.reason || ''] || '—' }}{{ last.name ? ' · ' + last.name : '' }}</span>
        <span v-if="catalog.pending_deliveries">待投递 {{ catalog.pending_deliveries }}</span>
      </div>
    </SCard>
    <SCard>
      <div class="table-toolbar"><SInput v-model="query" placeholder="搜索安排" aria-label="搜索安排" /><span class="toolbar-spacer"></span><SButton :disabled="historyLoading" @click="history()">轮询记录</SButton><SButton class="icon-button" :disabled="loading || busy" aria-label="刷新安排" @click="load"><UiIcon name="refresh" :size="16" /></SButton></div>
      <div class="table-scroll"><STable>
        <thead><tr><th>安排</th><th>抽中概率</th><th>时间</th><th>今日次数</th><th>执行器</th><th>当前状态</th><th>启用</th><th>操作</th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.id">
          <td><strong>{{ row.data.name }}</strong><span class="cell-sub event-id">{{ row.event_source }}</span></td>
          <td>{{ levels[row.data.priority - 1] }}</td><td class="nowrap">{{ row.data.start_time === null ? '不限' : row.data.start_time + '～' + (row.data.end_time! < row.data.start_time ? '次日 ' : '') + row.data.end_time }}</td>
          <td class="nowrap">{{ row.today_count }} / {{ row.data.daily_max ?? '不限' }}</td><td>{{ executorSummary(row.bindings, row.wildcard_bindings) }}<span v-if="row.wildcard_bindings.length" class="cell-sub">通配 {{ row.wildcard_bindings.length }}</span></td><td><STag :label="reasons[row.reason] || '可参与抽选'" :status="row.eligible ? 'enabled' : 'idle'" /></td>
          <td><SSwitch :model-value="row.data.enabled" :disabled="busy" :label="'启用' + row.data.name" @update:model-value="toggleItem(row, $event)" /></td>
          <td><div class="row-actions"><SButton :disabled="busy" @click="edit(row)">快捷配置</SButton><SButton :disabled="historyLoading" @click="history(row.id)">记录</SButton><SButton :disabled="busy" @click="removing = row; error = ''">删除</SButton></div></td>
        </tr><tr v-if="!rows.length"><td colspan="8">暂无安排</td></tr></tbody>
      </STable></div>
    </SCard>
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
        <details :open="advanced" @toggle="advanced = ($event.target as HTMLDetailsElement).open">
          <summary>
            <UiIcon name="settings" :size="16" />高级触发条件
            <span v-if="draft.state_conditions.length" class="pill">{{ draft.state_conditions.length }}</span>
            <UiIcon class="arrow" name="right" :size="16" />
          </summary>
          <div class="rules" @invalid.capture="advanced = true">
            <SystemStateConditions v-model:rules="draft.state_conditions" v-model:mode="draft.condition_mode" :catalog="catalog?.states || []" :disabled="busy" />
          </div>
        </details>
      </div>
      <SourceBindings v-if="editing" v-model="changes" :bindings="ownBindings" :wildcard-bindings="wildcardBindings" :disabled="busy" />
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </SForm>
    <template #footer><SButton :disabled="busy" @click="editing = false">取消</SButton><SButton variant="primary" type="submit" form="arrangement-item" :disabled="busy">保存</SButton></template>
  </UiModal>
  <UiModal :open="!!removing" title="删除安排" @close="!busy && (removing = null)"><strong>{{ removing?.data.name }}</strong><p>一并删除 {{ removing?.binding_count || 0 }} 个直接绑定</p><p v-if="error" class="form-error">{{ error }}</p><template #footer><SButton :disabled="busy" @click="removing = null">取消</SButton><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>
  <UiModal :open="historyOpen" :title="historyId ? '安排触发记录' : '轮询记录'" wide @close="historyOpen = false">
    <div class="table-scroll"><STable><thead><tr><th>时间</th><th>安排</th><th>结果</th><th>候选数</th><th>当日累计</th><th>投递</th></tr></thead><tbody>
      <tr v-for="row in historyRows" :key="row.id"><td class="nowrap">{{ formatDate(row.at) }}</td><td>{{ row.data.name || '—' }}</td><td>{{ reasons[row.data.reason] || row.data.reason }}</td><td>{{ row.data.candidate_count }}</td><td>{{ row.payload.today_count ?? '—' }}</td><td :title="row.error">{{ delivery[row.delivery_status] || row.delivery_status }}</td></tr>
      <tr v-if="!historyRows.length"><td colspan="6">{{ historyLoading ? '加载中' : '暂无记录' }}</td></tr>
    </tbody></STable></div>
    <template #footer><SButton v-if="historyBefore" :disabled="historyLoading" @click="history(undefined, true)">加载更多</SButton><SButton @click="historyOpen = false">关闭</SButton></template>
  </UiModal>
</template>

<style scoped>
.arrangements-page{display:grid;gap:18px;padding-bottom:70px}
.clock-status{display:flex;gap:12px 24px;flex-wrap:wrap;color:var(--muted);font-size:12px;padding:16px 20px}.clock-status strong{color:var(--ink);font-weight:500}
.table-scroll{overflow-x:auto}.event-id{font-size:11px;overflow-wrap:anywhere}.row-actions{white-space:nowrap}
.arrangement-fields { display:grid; gap:16px; color:var(--ink); font-size:13px; }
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
summary { list-style:none; }
summary::-webkit-details-marker { display:none; }
.arrow { margin-left:auto; transition:transform var(--s-motion); }
details[open] .arrow { transform:rotate(90deg); }
@media(max-width:600px) {
  .field-pair:not(.times) { grid-template-columns:minmax(0,1fr); }
  .times { gap:8px; }
  .times input { min-width:0; width:100%; }
}
</style>
