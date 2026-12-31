<script setup lang="ts">
import { systemZone } from '../../../timezone'
import { useSystemPanel } from '../panel-api'
import { ref, reactive, computed, watch, onMounted, onUnmounted, UiIcon, UiModal, formatDate } from '../panel-ui'
import ProviderParameters from './ProviderParameters.vue'
const panel = useSystemPanel('calendar')
const props = defineProps<{ tab: string; openSubscriptions?: boolean }>()
const emit = defineEmits<{ subscriptionsClosed: [] }>()
const today = new Date().toLocaleDateString('sv-SE', { timeZone: systemZone.value })
const scheduleTime = computed(() => new Intl.DateTimeFormat('sv-SE', { timeZone: systemZone.value, dateStyle: 'short', timeStyle: 'medium' }))
const month=ref(today.slice(0,7)), selected=ref(''), selectedDay=ref('')
const state=ref<any>({objects:[],occurrences:[],documents:[],today:''}), busy=ref(false), error=ref(''), deleting=ref<any>(null)
const editor=ref(''), draft=reactive<any>({}), json=ref('{}'), weekdays=ref<number[]>([]), file=ref<HTMLInputElement>()
const actionBusy = ref(false), actionError = ref('')
const subscriptionsOpen = ref(false), subscriptionsLoading = ref(false), subscriptionsError = ref('')
const subscriptionCalendar = ref('')

interface SubscriptionRow {
  id: string
  calendar_id: string
  version: number
  data: { title: string; provider: string; coverage_start?: string; coverage_end?: string; last_sync?: number; error?: string; enabled?: boolean }
}
interface SubscriptionProvider {
  id: string
  name: string
  parameters?: { properties?: Record<string, { default?: unknown }> }
}
const subscriptions = ref<SubscriptionRow[]>([])
const providers = ref<SubscriptionProvider[]>([])

interface ScheduleRow {
  id: string
  calendar_id: string
  subscription_id: string
  matched_start: string
  matched_cancelled: boolean
  data: { title: string; all_day?: boolean; cancelled?: boolean; repeat?: { freq?: string } }
}
interface SchedulePage {
  items: ScheduleRow[]
  calendars: { id: string; data: { title: string } }[]
  page: number
  page_size: number
  total: number
}
const schedulePage = ref<SchedulePage>({ items: [], calendars: [], page: 1, page_size: 20, total: 0 })
const schedulePages = computed(() => Math.max(1, Math.ceil(schedulePage.value.total / schedulePage.value.page_size)))
const filters = reactive({ query: '', includeCancelled: false, range: 'future', start: today + 'T00:00', end: today + 'T23:59:59' })
const frequencies: Record<string, string> = { none: '一次', daily: '每日', weekly: '每周', monthly: '每月', yearly: '每年' }
const calendars=computed(()=>props.tab==='schedules' ? schedulePage.value.calendars : state.value.objects.filter((r:any)=>r.kind==='calendar'))
const occurrences=computed(()=>state.value.occurrences.filter((r:any)=>!selectedDay.value||r.start.slice(0,10)<=selectedDay.value&&(r.end.slice(0,10)>selectedDay.value||r.end.slice(0,10)===selectedDay.value&&(!r.all_day||r.start===r.end))))
const docs=computed(()=>state.value.documents.filter((r:any)=>!draft.filter||r.ref.includes(draft.filter)))
const cells=computed(()=>{
 const first=new Date(month.value+'-01T12:00:00'),offset=(first.getDay()+6)%7,last=new Date(first.getFullYear(),first.getMonth()+1,0).getDate()
 return Array.from({length:Math.ceil((offset+last)/7)*7},(_,i)=>{
 const n=i-offset+1,day=month.value+'-'+String(n).padStart(2,'0')
 return n>0&&n<=last?{day,n,items:state.value.occurrences.filter((r:any)=>r.start.slice(0,10)<=day&&(r.end.slice(0,10)>day||r.end.slice(0,10)===day&&(!r.all_day||r.start===r.end)))}:null
 })
})
const parameters=computed({get:()=>{try{return JSON.parse(json.value)}catch{return {}}},set:(value)=>{json.value=JSON.stringify(value,null,2)}})
const provider=computed(()=>providers.value.find(row=>row.id===draft.provider))
const providerNames = computed(() => new Map(providers.value.map(row => [row.id, row.name])))
let generation=0
let subscriptionGeneration = 0
let searchTimer: ReturnType<typeof setTimeout> | undefined
async function load(page = schedulePage.value.page){
 if (searchTimer) {
   page = 1
   clearTimeout(searchTimer)
   searchTimer = undefined
 }
 const serial=++generation;busy.value=true;error.value=''
 try{
   const params = new URLSearchParams()
   if (selected.value) params.set('calendar_id', selected.value)
   if (props.tab === 'schedules') {
     params.set('page', String(page))
     params.set('query', filters.query.trim())
     params.set('include_cancelled', String(filters.includeCancelled))
     if (filters.range === 'custom') {
       if (!filters.start || !filters.end || Date.parse(filters.start + 'Z') > Date.parse(filters.end + 'Z')) {
         schedulePage.value = { ...schedulePage.value, items: [], page: 1, total: 0 }
         throw new Error('请选择有效的起止时间')
       }
       params.set('start', filters.start)
       params.set('end', filters.end)
     }
     const data = await panel.api<SchedulePage>('schedules?' + params)
     if (serial === generation) schedulePage.value = data
   } else {
     const last = new Date(Number(month.value.slice(0,4)), Number(month.value.slice(5)), 0).getDate()
     params.set('start', month.value + '-01')
     params.set('end', month.value + '-' + last)
     const data = await panel.api<any>('state?' + params)
     if (serial === generation) state.value = data
   }
 }
 catch(e:any){if(serial===generation)error.value=e.message}finally{if(serial===generation)busy.value=false}
}
watch([() => props.tab, month, selected], () => { selectedDay.value = ''; void load(1) })
watch(() => [filters.range, filters.start, filters.end, filters.includeCancelled], () => {
  if (props.tab === 'schedules') void load(1)
})
watch(() => filters.query, () => {
  clearTimeout(searchTimer)
  if (props.tab === 'schedules') searchTimer = setTimeout(() => void load(1), 250)
})
onMounted(() => load())
onUnmounted(() => { generation++; subscriptionGeneration++; clearTimeout(searchTimer) })
function shift(n:number){const d=new Date(month.value+'-01T12:00:00');d.setMonth(d.getMonth()+n);month.value=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')}
function act<T = any>(tool:string,payload:Record<string, unknown>){return panel.api<T>('action',{tool,...payload})}

async function loadSubscriptions() {
  const serial = ++subscriptionGeneration
  subscriptionsLoading.value = true
  subscriptionsError.value = ''
  try {
    const [items, sources] = await Promise.all([
      act<SubscriptionRow[]>('calendar_subscription', { action: 'list', calendar_id: subscriptionCalendar.value }),
      act<SubscriptionProvider[]>('calendar_subscription', { action: 'providers' }),
    ])
    if (serial === subscriptionGeneration) {
      subscriptions.value = items
      providers.value = sources
    }
  } catch (e: any) {
    if (serial === subscriptionGeneration) subscriptionsError.value = e.message
  } finally {
    if (serial === subscriptionGeneration) subscriptionsLoading.value = false
  }
}
function openSubscriptions() {
  subscriptionCalendar.value = selected.value
  subscriptionsOpen.value = true
  subscriptions.value = []
  actionError.value = ''
  void loadSubscriptions()
}
function selectSubscriptionCalendar(value: string) {
  subscriptionCalendar.value = value
  void loadSubscriptions()
}
function closeSubscriptions() {
  if (actionBusy.value) return
  subscriptionsOpen.value = false
  subscriptionGeneration++
  subscriptionsLoading.value = false
  actionError.value = ''
  emit('subscriptionsClosed')
}
watch(() => props.openSubscriptions, value => { if (value) openSubscriptions() }, { immediate: true })
watch(() => props.tab, tab => { if (tab !== 'schedules') subscriptionsOpen.value = false })

async function refreshAfterAction() {
  await Promise.all([load(), subscriptionsOpen.value ? loadSubscriptions() : undefined])
}
async function edit(kind:string,row?:any){
 if (actionBusy.value) return
 actionError.value = ''
 if (kind === 'document' && row?.ref && !row.key) {
   actionBusy.value = true
   try {
     row = await act('calendar_data', { action: 'get', ref: row.ref, namespace: 'notes', key: 'memo' })
   } catch (e: any) {
     actionError.value = e.message
     return
   } finally {
     actionBusy.value = false
   }
 }
 editor.value=kind;Object.keys(draft).forEach(k=>delete draft[k]);const d=row?.data||{}
 const calendar = kind === 'subscription' ? subscriptionCalendar.value : selected.value
 Object.assign(draft,{id:row?.id||'',version:row?.version||0,calendar_id:row?.calendar_id||calendar||'personal',title:d.title||'',timezone:d.timezone||systemZone.value,enabled:d.enabled??true,start:d.start||((selectedDay.value||month.value+'-01')+'T09:00'),end:d.end||((selectedDay.value||month.value+'-01')+'T10:00'),all_day:d.all_day||false,visible:d.visible!==false,description:d.description||'',category:d.category||'',freq:d.repeat?.freq||'none',interval:d.repeat?.interval||1,count:d.repeat?.count||'',until:d.repeat?.until||'',reminders:(d.reminders||[]).join(','),provider:d.provider||providers.value[0]?.id||'',refresh_seconds:d.refresh_seconds||21600,ref:row?.ref||'',namespace:row?.namespace||'notes',key:row?.key||'memo',base:d})
 weekdays.value=d.repeat?.weekdays||[]
 json.value=JSON.stringify(kind==='document'?row?.value??{}:kind==='state'?(d.values||{}):(d.params||{}),null,2)
 if(kind==='subscription'&&!row)defaults()
}
function defaults(){json.value=JSON.stringify(Object.fromEntries(Object.entries(provider.value?.parameters?.properties||{}).filter(([,v])=>'default' in v).map(([k,v])=>[k,v.default])),null,2)}
function onProvider(){defaults()}
function save(){
 return runAction(async () => {
 const common={id:draft.id,expected_version:draft.version}
 if(editor.value==='calendar')await act('calendar_manage',{...common,action:'save',data:{...draft.base,title:draft.title,timezone:draft.timezone,enabled:draft.enabled}})
 if(editor.value==='schedule'){
 const repeat:any={freq:draft.freq,interval:Number(draft.interval)}
 if(draft.count)repeat.count=Number(draft.count);if(draft.until)repeat.until=draft.until;if(draft.freq==='weekly'&&weekdays.value.length)repeat.weekdays=weekdays.value
 await act('calendar_schedule',{...common,action:'save',calendar_id:draft.calendar_id,data:{...draft.base,title:draft.title,description:draft.description,start:draft.start,end:draft.end,timezone:draft.timezone,all_day:draft.all_day,visible:draft.visible,category:draft.category,repeat,reminders:draft.reminders?draft.reminders.split(',').map(Number):[]}})
 }
 if(editor.value==='subscription')await act('calendar_subscription',{...common,action:'save',calendar_id:draft.calendar_id,data:{...draft.base,title:draft.title,provider:draft.provider,params:JSON.parse(json.value),enabled:draft.enabled,refresh_seconds:Number(draft.refresh_seconds)}})
 if(editor.value==='document')await act('calendar_data',{action:'set',ref:draft.ref,namespace:draft.namespace,key:draft.key,value:JSON.parse(json.value),expected_version:draft.version})
 editor.value=''
 })
}
async function runAction(operation: () => Promise<unknown>) {
  if (actionBusy.value) return
  actionBusy.value = true
  actionError.value = ''
  try {
    await operation()
    await refreshAfterAction()
  } catch (e: any) {
    actionError.value = e.message
  } finally {
    actionBusy.value = false
  }
}
function sync(row: SubscriptionRow) {
  return runAction(() => act('calendar_subscription', { action: 'sync', id: row.id }))
}
function remove() {
  return runAction(async () => {
    const row = deleting.value
    if (row.kind === 'document') {
      await act('calendar_data', { action: 'delete', ref: row.ref, namespace: row.namespace, key: row.key, expected_version: row.version })
    } else {
      await act('calendar_manage', { action: 'delete', id: row.id })
    }
    deleting.value = null
  })
}
function importFile(event: Event) {
  const input = event.target as HTMLInputElement
  const selectedFile = input.files?.[0]
  input.value = ''
  if (!selectedFile) return
  return runAction(async () => act('calendar_subscription', {
    action: 'import_ics', calendar_id: subscriptionCalendar.value || 'personal',
    data: { title: selectedFile.name, content: await selectedFile.text() },
  }))
}
function time(value:string){return value.replace('T',' ').replace(/([+-]\d\d:\d\d|Z)$/,'')}
function add(){void edit(props.tab==='calendars'?'calendar':props.tab==='data'?'document':'schedule')}
</script>
<template>
<div class="calendar-page">
 <div v-if="error" class="error">{{error}}</div>
 <div v-if="actionError && !subscriptionsOpen && !editor && !deleting" class="error" role="alert">{{ actionError }}</div>
 <div class="toolbar"><SSelect v-model="selected" aria-label="日历"><option value="">全部日历</option><option v-for="row in calendars" :key="row.id" :value="row.id">{{row.data.title||row.id}}</option></SSelect><template v-if="tab==='calendar'"><SButton aria-label="上月" @click="shift(-1)">‹</SButton><SInput v-model="month" type="month"/><SButton aria-label="下月" @click="shift(1)">›</SButton></template><SInput v-if="tab==='data'" v-model="draft.filter" placeholder="对象 ID"/>
   <template v-if="tab === 'schedules'">
     <SInput v-model="filters.query" type="search" placeholder="搜索日程" aria-label="搜索日程" />
     <SSelect v-model="filters.range" aria-label="日期区间"><option value="future">今后</option><option value="custom">具体时间段</option></SSelect>
     <SCheckbox v-model="filters.includeCancelled">显示已取消</SCheckbox>
   </template>
 </div>
 <template v-if="tab==='calendar'">
 <div class="month-grid"><span v-for="name in ['一','二','三','四','五','六','日']" :key="name" class="weekday">{{name}}</span>
 <button v-for="(cell,i) in cells" :key="i" class="day-cell" :class="{today:cell?.day===state.today,selected:cell?.day===selectedDay,blank:!cell}" :disabled="!cell" @click="selectedDay=selectedDay===cell?.day?'':cell!.day"><template v-if="cell"><span class="day-number">{{cell.n}}</span><span v-for="item in cell.items.slice(0,3)" :key="item.id" class="day-event">{{item.title}}</span><small v-if="cell.items.length>3">+{{cell.items.length-3}}</small></template></button>
 </div>
 <div class="agenda"><button v-for="item in occurrences" :key="item.id" @click="edit('document',{ref:item.id})"><span>{{time(item.start)}}</span><strong>{{item.title}}</strong><small>{{item.calendar_id}}</small></button><SEmpty v-if="!occurrences.length" /></div>
 </template>
 <section v-else-if="tab === 'schedules'" class="schedule-list">
   <div v-if="filters.range === 'custom'" class="toolbar schedule-range">
     <SFormItem label="开始时间（系统时区）" for="schedule-range-start"><SInput id="schedule-range-start" v-model="filters.start" type="datetime-local" step="1" /></SFormItem>
     <SFormItem label="结束时间（系统时区）" for="schedule-range-end"><SInput id="schedule-range-end" v-model="filters.end" type="datetime-local" step="1" /></SFormItem>
   </div>
   <div class="table-scroll" :aria-busy="busy"><STable>
     <thead><tr><th>日程</th><th>开始</th><th>重复</th><th>日历</th><th>操作</th></tr></thead>
     <tbody>
       <tr v-for="row in schedulePage.items" :key="row.id">
         <td>{{ row.data.title }}<STag v-if="row.matched_cancelled" :label="row.data.cancelled ? '已取消' : '本次已取消'" /><small class="cell-sub">{{ row.id }}</small></td>
         <td>{{ row.data.all_day ? row.matched_start.slice(0, 10) : scheduleTime.format(new Date(row.matched_start)) }}</td>
         <td>{{ frequencies[row.data.repeat?.freq || 'none'] }}</td><td>{{ row.calendar_id }}</td>
         <td class="row-actions"><SButton v-if="!row.subscription_id" @click="edit('schedule', row)">编辑</SButton><SButton @click="edit('document', { ref: row.id })">资料</SButton><SButton v-if="!row.subscription_id" @click="deleting = row">删除</SButton></td>
       </tr>
       <tr v-if="!schedulePage.items.length"><td colspan="5">{{ busy ? '加载中…' : '没有符合条件的日程' }}</td></tr>
     </tbody>
   </STable></div>
   <nav v-if="schedulePage.total" class="pagination schedule-pagination" aria-label="日程分页">
     <span>共 {{ schedulePage.total }} 条</span>
     <div class="row-actions">
       <SButton class="icon-button" aria-label="上一页" :disabled="busy || schedulePage.page === 1" @click="load(schedulePage.page - 1)"><UiIcon name="left" :size="16" /></SButton>
       <span class="schedule-page-number" aria-live="polite">{{ schedulePage.page }} / {{ schedulePages }}</span>
       <SButton class="icon-button" aria-label="下一页" :disabled="busy || schedulePage.page === schedulePages" @click="load(schedulePage.page + 1)"><UiIcon name="right" :size="16" /></SButton>
     </div>
   </nav>
 </section>
 <div v-else-if="tab==='calendars'" class="table-scroll"><STable><thead><tr><th>日历</th><th>ID</th><th>时区</th><th>操作</th></tr></thead><tbody><tr v-for="row in calendars" :key="row.id"><td>{{row.data.title}}</td><td>{{row.id}}</td><td>{{row.data.timezone}}</td><td class="row-actions"><SButton @click="edit('calendar',row)">编辑</SButton><SButton @click="edit('document',{ref:row.id})">资料</SButton><SButton @click="deleting=row">删除</SButton></td></tr></tbody></STable></div>
 <div v-else-if="tab==='data'" class="table-scroll"><STable><thead><tr><th>对象</th><th>命名空间</th><th>键</th><th>版本</th><th>操作</th></tr></thead><tbody><tr v-for="row in docs" :key="row.ref+row.namespace+row.key"><td>{{row.ref}}</td><td>{{row.namespace}}</td><td>{{row.key}}</td><td>{{row.version}}</td><td class="row-actions"><SButton @click="edit('document',row)">编辑</SButton><SButton @click="deleting={...row,kind:'document'}">删除</SButton></td></tr></tbody></STable></div>
 <div class="floating-actions">
   <SButton :disabled="busy || actionBusy" aria-label="刷新" @click="load()"><UiIcon name="refresh" /></SButton>
   <SButton v-if="tab === 'calendar'" @click="edit('document', { ref: 'day:' + (selected || 'personal') + ':' + (selectedDay || state.today) })">日期资料</SButton>
   <SButton v-if="tab === 'schedules'" @click="openSubscriptions">管理订阅</SButton>
   <SButton variant="primary" @click="add"><UiIcon name="plus" />新增</SButton>
 </div>
 <UiModal :open="subscriptionsOpen" title="管理订阅" wide @close="closeSubscriptions">
   <div class="subscription-filter">
     <SSelect :model-value="subscriptionCalendar" aria-label="订阅所属日历" :disabled="actionBusy" @update:model-value="selectSubscriptionCalendar">
       <option value="">全部日历</option>
       <option v-for="row in calendars" :key="row.id" :value="row.id">{{ row.data.title || row.id }}</option>
     </SSelect>
   </div>
   <div v-if="subscriptionsError || actionError" class="error" role="alert">{{ subscriptionsError || actionError }}</div>
   <div v-if="subscriptionsLoading && !subscriptions.length" role="status">加载中…</div>
   <SEmpty v-else-if="!subscriptions.length && !subscriptionsError" label="暂无订阅" />
   <div v-else-if="subscriptions.length" class="table-scroll">
     <STable>
       <thead><tr><th>订阅</th><th>来源</th><th>覆盖</th><th>更新</th><th>状态</th><th>操作</th></tr></thead>
       <tbody>
         <tr v-for="row in subscriptions" :key="row.id">
           <td>{{ row.data.title }}<small class="cell-sub">{{ row.id }}</small></td>
           <td>{{ providerNames.get(row.data.provider) || row.data.provider }}</td>
           <td>{{ row.data.coverage_start || '—' }}<br>{{ row.data.coverage_end || '—' }}</td>
           <td>{{ row.data.last_sync ? formatDate(row.data.last_sync) : '—' }}</td>
           <td><STag :label="row.data.error || (!providerNames.has(row.data.provider) ? '来源不可用' : row.data.enabled === false ? '停用' : '启用')" /></td>
           <td><div class="row-actions">
             <SButton :disabled="actionBusy || subscriptionsLoading" @click="sync(row)">同步</SButton>
             <SButton :disabled="actionBusy || subscriptionsLoading" @click="edit('subscription', row)">编辑</SButton>
             <SButton :disabled="actionBusy || subscriptionsLoading" @click="edit('document', { ref: row.id })">资料</SButton>
             <SButton :disabled="actionBusy || subscriptionsLoading" @click="actionError = ''; deleting = row">删除</SButton>
           </div></td>
         </tr>
       </tbody>
     </STable>
   </div>
   <input ref="file" type="file" accept=".ics,text/calendar" hidden @change="importFile" />
   <template #footer>
     <SButton class="icon-button" aria-label="刷新订阅" :disabled="actionBusy || subscriptionsLoading" @click="loadSubscriptions"><UiIcon name="refresh" /></SButton>
     <SButton :disabled="actionBusy || subscriptionsLoading" @click="file?.click()">导入 ICS</SButton>
     <SButton variant="primary" :disabled="actionBusy || subscriptionsLoading || !providers.length" @click="edit('subscription')">新增订阅</SButton>
   </template>
 </UiModal>
 <UiModal :open="!!editor" :title="({calendar:'日历',schedule:'日程',subscription:'订阅',document:'资料'} as any)[editor]||''" @close="!actionBusy && (editor = '', actionError = '')">
 <div class="form-stack">
 <template v-if="editor==='document'"><SFormItem label="对象"><SInput v-model="draft.ref"/></SFormItem><SFormItem label="命名空间"><SInput v-model="draft.namespace"/></SFormItem><SFormItem label="键"><SInput v-model="draft.key"/></SFormItem><SFormItem label="内容"><STextarea v-model="json" :rows="12"/></SFormItem></template>
 <template v-else><SFormItem label="名称"><SInput v-model="draft.title"/></SFormItem><SFormItem v-if="editor!=='calendar'" label="日历"><SSelect v-model="draft.calendar_id" :disabled="!!draft.id"><option v-for="row in calendars" :key="row.id" :value="row.id">{{row.data.title}}</option></SSelect></SFormItem>
 <SFormItem v-if="editor!=='subscription'" label="时区"><SInput v-model="draft.timezone"/></SFormItem>
 <template v-if="editor==='schedule'"><SFormItem label="开始"><SInput v-model="draft.start"/></SFormItem><SFormItem label="结束"><SInput v-model="draft.end"/></SFormItem><SFormItem label="全天"><SSwitch v-model="draft.all_day" label="全天" /></SFormItem><SFormItem label="前端可见"><SSwitch v-model="draft.visible" label="前端可见" /></SFormItem><SFormItem label="描述"><STextarea v-model="draft.description"/></SFormItem><SFormItem label="分类"><SInput v-model="draft.category"/></SFormItem><SFormItem label="重复"><SSelect v-model="draft.freq"><option value="none">一次</option><option value="daily">每日</option><option value="weekly">每周</option><option value="monthly">每月</option><option value="yearly">每年</option></SSelect></SFormItem><template v-if="draft.freq!=='none'"><SFormItem label="间隔"><SInput v-model="draft.interval" type="number" min="1"/></SFormItem><div v-if="draft.freq==='weekly'" class="weekdays"><SButton v-for="(name,i) in ['一','二','三','四','五','六','日']" :key="i" :class="{chosen:weekdays.includes(i)}" @click="weekdays=weekdays.includes(i)?weekdays.filter(d=>d!==i):[...weekdays,i]">{{name}}</SButton></div><SFormItem label="次数"><SInput v-model="draft.count" type="number" min="1"/></SFormItem><SFormItem label="截止"><SInput v-model="draft.until" type="date"/></SFormItem></template><SFormItem label="提前提醒 · 分钟"><SInput v-model="draft.reminders" placeholder="5,30"/></SFormItem></template>
 <template v-if="editor==='subscription'"><SFormItem label="来源"><SSelect v-model="draft.provider" @change="onProvider"><option v-for="p in providers" :key="p.id" :value="p.id">{{p.name}}</option></SSelect></SFormItem><ProviderParameters :schema="provider?.parameters" v-model="parameters"/><SFormItem label="更新间隔 · 秒"><SInput v-model="draft.refresh_seconds" type="number" min="300"/></SFormItem></template>
 <SFormItem v-if="editor!=='schedule'" label="启用"><SSwitch v-model="draft.enabled" label="启用" /></SFormItem></template>
 <div v-if="actionError" class="error" role="alert">{{ actionError }}</div></div>
 <template #footer><SButton :disabled="actionBusy" @click="editor = ''; actionError = ''">取消</SButton><SButton variant="primary" :loading="actionBusy" @click="save">保存</SButton></template>
 </UiModal>
 <UiModal :open="!!deleting" title="删除" @close="!actionBusy && (deleting = null, actionError = '')"><strong>{{deleting?.data?.title||deleting?.key||deleting?.id}}</strong><div v-if="actionError" class="error" role="alert">{{ actionError }}</div><template #footer><SButton :disabled="actionBusy" @click="deleting = null; actionError = ''">取消</SButton><SButton variant="danger" :loading="actionBusy" @click="remove">删除</SButton></template></UiModal>
</div>
</template>
<style scoped>
.schedule-list { padding-bottom: 64px; }
.schedule-range { margin-top: 0; }
.schedule-range :deep(.s-input) { max-width: none; }
.schedule-pagination { margin-top: 12px; flex-wrap: wrap; }
.schedule-pagination .row-actions { align-items: center; }
.schedule-page-number { padding-inline: 4px; }
.subscription-filter { display: flex; margin-bottom: 12px; }
.toolbar{display:flex;gap:10px;align-items:center;margin:20px 0;flex-wrap:wrap}.toolbar .s-select{min-width:150px}.toolbar .s-input{max-width:200px}.month-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--surface)}.weekday{padding:12px;text-align:center;background:var(--surface-alt);color:var(--muted);font-size:12px}.day-cell{border:0;border-top:1px solid var(--border);border-right:1px solid var(--border);background:var(--surface);color:var(--ink);text-align:left;min-height:108px;padding:9px;display:flex;flex-direction:column;gap:4px;cursor:pointer;transition:background .2s}.day-cell:hover,.day-cell.selected{background:var(--surface-alt)}.day-cell.today .day-number{color:var(--accent);font-weight:700}.day-cell.blank{background:var(--canvas);cursor:default}.day-event{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--accent)}.day-number{font-size:12px}.agenda{display:grid;margin-top:18px;gap:6px}.agenda button{display:flex;gap:15px;text-align:left;padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--ink);cursor:pointer}.agenda button span,.agenda button small{font-size:12px;color:var(--muted)}.agenda button strong{font-size:13px;flex:1}.row-actions{display:flex;gap:6px;flex-wrap:wrap}.form-stack{display:grid;gap:14px}.weekdays{display:flex;gap:5px}.chosen{color:var(--accent);border-color:var(--accent)}.floating-actions{position:fixed;right:28px;bottom:26px;display:flex;gap:8px;z-index:10}.error{color:var(--negative);margin:10px 0}.cell-sub{display:block;font-size:11px;color:var(--muted);margin-top:3px}@media(max-width:700px){.day-cell{min-height:78px;padding:5px}.agenda button{flex-wrap:wrap}.floating-actions{right:15px;bottom:15px}}
</style>
