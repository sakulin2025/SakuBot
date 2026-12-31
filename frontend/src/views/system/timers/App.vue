<script setup lang="ts">
import { systemZone } from '../../../timezone'
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { useSystemPanel } from '../panel-api'
import { UiIcon, UiModal, formatDate } from '../panel-ui'
import SourceBindings from '../../../components/events/SourceBindings.vue'
import { watch } from 'vue'
import { bindingChanges, executorSummary, type Binding, type BindingChange } from '../../../components/events/types'
interface Definition { name: string; enabled: boolean; timing: 'once' | 'interval' | 'daily'; interval_seconds: number; daily_time: string; at: string; timezone: string }
interface Timer { id: string; version: number; data: Definition; next_at: number | null; completed: boolean; error: string; event_source: string; bindings: Binding[]; wildcard_bindings: Binding[]; binding_count: number }
interface TimerEvent { id: string; at: number; payload: {name: string; scheduled_at: number; observed_at: number}; delivery_status: string; error: string }
const panel = useSystemPanel('timers')
const rows = ref<Timer[]>([]), query = ref(''), editing = ref(false), removing = ref<Timer | null>(null), busy = ref(false), loading = ref(false), error = ref('')
const defaults = (): Definition => ({name:'', enabled:true, timing:'daily', interval_seconds:300, daily_time:'09:00', at:'', timezone:systemZone.value})
const draft = reactive(defaults()), editId = ref(''), editVersion = ref(0), onceTime = ref('')
let originalOnceTime = '', originalZone = ''
const ownBindings = ref<Binding[]>([]), wildcardBindings = ref<Binding[]>([]), changes = ref<BindingChange[]>([])
const historyOpen = ref(false), historyRows = ref<TimerEvent[]>([]), historyId = ref(''), historyBefore = ref<number | null>(null), historyLoading = ref(false)
const labels = {once:'一次性',interval:'固定间隔',daily:'每日'}, deliveries: Record<string,string> = {pending:'待投递',delivered:'已投递'}
const filtered = computed(() => rows.value.filter(row => (row.data.name + row.id).toLowerCase().includes(query.value.toLowerCase())))
const clone = <T,>(value:T):T => JSON.parse(JSON.stringify(value))
const failure = (e:unknown) => e instanceof Error ? e.message : '操作失败'
function localParts(at: number, zone: string) {
  const parts = new Intl.DateTimeFormat('en-GB',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(at)
  return Object.fromEntries(parts.filter(row=>row.type !== 'literal').map(row=>[row.type,Number(row.value)]))
}
function localInput(at: string, zone: string) {
  if (!at) return ''
  const p = localParts(new Date(at).getTime(),zone), pad=(n:number|undefined)=>String(n).padStart(2,'0')
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}`
}
function absoluteTime(value:string, zone:string) {
  const target=new Date(value+'Z').getTime()
  if (!Number.isFinite(target)) throw new Error('一次性时间无效')
  let guess=target
  for(let i=0;i<4;i++) {
    const shown=localParts(guess,zone), local=Date.UTC(shown.year!,shown.month!-1,shown.day!,shown.hour!,shown.minute!,shown.second!) + ((guess%1000)+1000)%1000
    if (local===target) return new Date(guess).toISOString()
    guess += target-local
  }
  throw new Error('所选时区不存在该本地时间')
}
watch(()=>draft.timing, value=>{if(value==='interval' && !draft.interval_seconds) draft.interval_seconds=300;if(value==='daily' && !draft.daily_time) draft.daily_time='09:00'})
let alive = true, epoch = 0, timer: ReturnType<typeof setTimeout> | undefined, refreshing: Promise<void> | undefined
async function load() {
  if (refreshing) return refreshing
  const revision = epoch
  loading.value = true
  refreshing = (async () => {
    try { const result = await panel.api<Timer[]>('schedules'); if (alive && revision === epoch) rows.value = result }
    catch (e) { if (alive && revision === epoch) error.value = failure(e) }
    finally { loading.value = false }
  })()
  try { await refreshing } finally { refreshing = undefined }
}
async function poll() { if (!busy.value) await load(); if (alive) timer = setTimeout(poll, 5000) }
async function mutate(operation:()=>Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''; epoch++
  try { await operation(); panel.toast('已保存') }
  catch (e) { error.value = failure(e); panel.toast(error.value,true) }
  finally { busy.value = false; await refreshing; if (alive) await load() }
}
function edit(row?:Timer) {
  Object.assign(draft, clone(row?.data || defaults()))
  editId.value = row?.id || ''; editVersion.value = row?.version || 0
  onceTime.value = localInput(draft.at,draft.timezone)
  originalOnceTime = onceTime.value; originalZone = draft.timezone
  ownBindings.value = clone(row?.bindings || []); wildcardBindings.value = clone(row?.wildcard_bindings || []); changes.value = []
  error.value = ''; editing.value = true
}
async function save() {
  await mutate(async () => {
    const at=draft.timing === 'once' ? draft.at && onceTime.value === originalOnceTime && draft.timezone === originalZone ? draft.at : absoluteTime(onceTime.value,draft.timezone) : ''
    const definition = {...clone(draft), at, daily_time:draft.timing === 'daily' ? draft.daily_time : '', interval_seconds:draft.timing === 'interval' ? Number(draft.interval_seconds) : 0}
    await panel.api('schedules',{action:'save',id:editId.value,definition,bindings:bindingChanges(changes.value),...(editId.value ? {expected_version:editVersion.value} : {})})
    editing.value = false
  })
}
async function toggle(row:Timer, enabled:boolean) {
  await mutate(async () => { await panel.api('schedules',{action:'save',id:row.id,expected_version:row.version,definition:{enabled}}) })
}
async function remove() {
  const row = removing.value
  if (!row) return
  await mutate(async () => { await panel.api('schedules',{action:'delete',id:row.id,expected_version:row.version}); removing.value = null })
}
async function history(id?:string,more=false) {
  if (historyLoading.value) return
  if (!more) { historyId.value = id || ''; historyRows.value = []; historyBefore.value = null; historyOpen.value = true }
  historyLoading.value = true
  try {
    const result = await panel.api<{items:TimerEvent[];next_before:number|null}>('schedules',{action:'history',id:historyId.value,...(more ? {before:historyBefore.value} : {})})
    if (alive) {historyRows.value = more ? [...historyRows.value,...result.items] : result.items; historyBefore.value = result.next_before}
  } catch (e) { if (alive) {error.value = failure(e);panel.toast(error.value,true)} }
  finally {historyLoading.value = false}
}
function timing(row:Timer) { return row.data.timing === 'daily' ? row.data.daily_time + ' · ' + row.data.timezone : row.data.timing === 'interval' ? row.data.interval_seconds + ' 秒' : row.data.at }
onMounted(poll)
onUnmounted(()=>{alive=false;epoch++;clearTimeout(timer)})
</script>
<template>
  <p v-if="error && !editing && !removing" class="form-error" role="alert">{{ error }}</p>
  <SCard class="timers-page">
    <div class="table-toolbar"><SInput v-model="query" placeholder="搜索定时任务" aria-label="搜索定时任务" /><span class="toolbar-spacer"></span><SButton :disabled="historyLoading" @click="history()">触发记录</SButton><SButton class="icon-button" aria-label="刷新" :disabled="loading || busy" @click="load"><UiIcon name="refresh" :size="16" /></SButton></div>
    <div class="table-scroll"><STable><thead><tr><th>定时任务</th><th>规则</th><th>下次触发</th><th>执行器</th><th>状态</th><th>启用</th><th>操作</th></tr></thead><tbody>
      <tr v-for="row in filtered" :key="row.id"><td><strong>{{ row.data.name }}</strong><span class="cell-sub event-id">{{ row.event_source }}</span></td><td>{{ labels[row.data.timing] }}<span class="cell-sub">{{ timing(row) }}</span></td><td class="nowrap">{{ row.completed ? '已完成' : row.data.enabled ? formatDate(row.next_at) : '—' }}</td><td>{{ executorSummary(row.bindings, row.wildcard_bindings) }}<span v-if="row.wildcard_bindings.length" class="cell-sub">通配 {{ row.wildcard_bindings.length }}</span></td><td><STag :label="row.error || (row.completed ? '已完成' : row.data.enabled ? '等待触发' : '已暂停')" :status="row.error ? 'failed' : row.data.enabled && !row.completed ? 'enabled' : 'idle'" /></td><td><SSwitch :model-value="row.data.enabled" :disabled="busy" :label="'启用' + row.data.name" @update:model-value="toggle(row,$event)" /></td><td><div class="row-actions"><SButton :disabled="busy" @click="edit(row)">快捷配置</SButton><SButton :disabled="historyLoading" @click="history(row.id)">记录</SButton><SButton :disabled="busy" @click="removing = row; error = ''">删除</SButton></div></td></tr>
      <tr v-if="!filtered.length"><td colspan="7">{{ loading ? '加载中' : '暂无定时任务' }}</td></tr>
    </tbody></STable></div>
  </SCard>
  <Teleport to="body"><div class="floating-actions"><SButton variant="primary" :disabled="busy || loading" @click="edit()"><UiIcon name="plus" :size="16" />新增定时任务</SButton></div></Teleport>
  <UiModal :open="editing" :title="editId ? '定时任务快捷配置' : '新增定时任务'" wide @close="!busy && (editing=false)">
    <SForm id="timer-editor" :disabled="busy" @submit="save">
      <SFormItem label="名称"><SInput v-model="draft.name" required /></SFormItem>
      <SFormItem label="时间规则"><SSelect v-model="draft.timing"><option value="daily">每日</option><option value="interval">固定间隔</option><option value="once">一次性</option></SSelect></SFormItem>
      <SFormItem v-if="draft.timing === 'daily'" label="每日时间"><SInput v-model="draft.daily_time" type="time" required /></SFormItem>
      <SFormItem v-if="draft.timing === 'interval'" label="间隔（秒）"><SInput v-model.number="draft.interval_seconds" type="number" min="30" max="31536000" step="1" required /></SFormItem>
      <SFormItem v-if="draft.timing === 'once'" label="一次性时间"><SInput v-model="onceTime" type="datetime-local" step="any" required /></SFormItem>
      <SFormItem label="时区"><SInput v-model="draft.timezone" required /></SFormItem>
      <SourceBindings v-if="editing" v-model="changes" :bindings="ownBindings" :wildcard-bindings="wildcardBindings" :disabled="busy" />
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </SForm>
    <template #footer><SButton :disabled="busy" @click="editing=false">取消</SButton><SButton variant="primary" type="submit" form="timer-editor" :loading="busy">保存</SButton></template>
  </UiModal>
  <UiModal :open="!!removing" title="删除定时任务" @close="!busy && (removing=null)"><strong>{{ removing?.data.name }}</strong><p>一并删除 {{ removing?.binding_count || 0 }} 个直接绑定</p><p v-if="error" class="form-error">{{ error }}</p><template #footer><SButton :disabled="busy" @click="removing=null">取消</SButton><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>
  <UiModal :open="historyOpen" title="定时触发记录" wide @close="historyOpen=false"><div class="table-scroll"><STable><thead><tr><th>定时任务</th><th>计划时间</th><th>生成时间</th><th>投递</th></tr></thead><tbody><tr v-for="row in historyRows" :key="row.id"><td>{{ row.payload.name }}</td><td>{{ formatDate(row.payload.scheduled_at) }}</td><td>{{ formatDate(row.payload.observed_at) }}</td><td :title="row.error">{{ deliveries[row.delivery_status] || row.delivery_status }}</td></tr><tr v-if="!historyRows.length"><td colspan="4">{{ historyLoading ? '加载中' : '暂无记录' }}</td></tr></tbody></STable></div><template #footer><SButton v-if="historyBefore" :disabled="historyLoading" @click="history(undefined,true)">加载更多</SButton><SButton @click="historyOpen=false">关闭</SButton></template></UiModal>
</template>
<style scoped>.timers-page{margin-bottom:75px}.table-scroll{overflow-x:auto}.event-id{font-size:11px;overflow-wrap:anywhere}.row-actions{white-space:nowrap}</style>
