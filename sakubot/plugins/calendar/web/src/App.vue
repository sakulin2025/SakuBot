<script setup lang="ts">
import { ref, reactive, computed, watch, onMounted, usePluginHost, UiIcon, UiModal, formatDate } from '@sakubot/ui'
import ProviderParameters from './ProviderParameters.vue'
const host=usePluginHost()
const tab=ref('calendar'), month=ref(new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'}).slice(0,7)), selected=ref(''), selectedDay=ref('')
const state=ref<any>({objects:[],providers:[],occurrences:[],documents:[],today:''}), busy=ref(false), error=ref(''), deleting=ref<any>(null)
const editor=ref(''), draft=reactive<any>({}), json=ref('{}'), weekdays=ref<number[]>([]), file=ref<HTMLInputElement>()
const calendars=computed(()=>state.value.objects.filter((r:any)=>r.kind==='calendar'))
const schedules=computed(()=>state.value.objects.filter((r:any)=>r.kind==='schedule'&&(!selected.value||r.calendar_id===selected.value)))
const subscriptions=computed(()=>state.value.objects.filter((r:any)=>r.kind==='subscription'&&(!selected.value||r.calendar_id===selected.value)))
const states=computed(()=>state.value.objects.filter((r:any)=>r.kind==='state'&&(!selected.value||r.calendar_id===selected.value)))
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
const provider=computed(()=>state.value.providers.find((r:any)=>r.id===draft.provider))
let generation=0
async function load(){
 const serial=++generation;busy.value=true;error.value=''
 try{const last=new Date(Number(month.value.slice(0,4)),Number(month.value.slice(5)),0).getDate();const data=await host.api<any>('state?start='+month.value+'-01&end='+month.value+'-'+last+(selected.value?'&calendar_id='+encodeURIComponent(selected.value):''));if(serial===generation)state.value=data}
 catch(e:any){if(serial===generation)error.value=e.message}finally{if(serial===generation)busy.value=false}
}
watch([month,selected],()=>{selectedDay.value='';load()});onMounted(load)
function shift(n:number){const d=new Date(month.value+'-01T12:00:00');d.setMonth(d.getMonth()+n);month.value=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')}
async function act(tool:string,payload:any){return await host.api<any>('action',{tool,...payload})}
function edit(kind:string,row?:any){
 if(kind==='document'&&row?.ref&&!row.key)row=state.value.documents.find((d:any)=>d.ref===row.ref&&d.namespace==='notes'&&d.key==='memo')||row
 editor.value=kind;error.value='';Object.keys(draft).forEach(k=>delete draft[k]);const d=row?.data||{}
 Object.assign(draft,{id:row?.id||'',version:row?.version||0,calendar_id:row?.calendar_id||selected.value||'personal',title:d.title||'',timezone:d.timezone||'Asia/Shanghai',enabled:d.enabled??true,start:d.start||((selectedDay.value||month.value+'-01')+'T09:00'),end:d.end||((selectedDay.value||month.value+'-01')+'T10:00'),all_day:d.all_day||false,description:d.description||'',category:d.category||'',freq:d.repeat?.freq||'none',interval:d.repeat?.interval||1,count:d.repeat?.count||'',until:d.repeat?.until||'',reminders:(d.reminders||[]).join(','),provider:d.provider||state.value.providers[0]?.id||'',refresh_seconds:d.refresh_seconds||21600,ref:row?.ref||'',namespace:row?.namespace||'notes',key:row?.key||'memo',base:d})
 weekdays.value=d.repeat?.weekdays||[]
 json.value=JSON.stringify(kind==='document'?row?.value??{}:kind==='state'?(d.values||{}):(d.params||{}),null,2)
 if(kind==='subscription'&&!row)defaults()
}
function defaults(){json.value=JSON.stringify(Object.fromEntries(Object.entries<any>(provider.value?.parameters?.properties||{}).filter(([k,v])=>'default' in v).map(([k,v])=>[k,v.default])),null,2)}
function onProvider(){defaults()}
async function save(){
 busy.value=true;error.value=''
 try{
 const common={id:draft.id,expected_version:draft.version}
 if(editor.value==='calendar')await act('calendar_manage',{...common,action:'save',data:{...draft.base,title:draft.title,timezone:draft.timezone,enabled:draft.enabled}})
 if(editor.value==='schedule'){
 const repeat:any={freq:draft.freq,interval:Number(draft.interval)}
 if(draft.count)repeat.count=Number(draft.count);if(draft.until)repeat.until=draft.until;if(draft.freq==='weekly'&&weekdays.value.length)repeat.weekdays=weekdays.value
 await act('calendar_schedule',{...common,action:'save',calendar_id:draft.calendar_id,data:{...draft.base,title:draft.title,description:draft.description,start:draft.start,end:draft.end,timezone:draft.timezone,all_day:draft.all_day,category:draft.category,repeat,reminders:draft.reminders?draft.reminders.split(',').map(Number):[]}})
 }
 if(editor.value==='subscription')await act('calendar_subscription',{...common,action:'save',calendar_id:draft.calendar_id,data:{...draft.base,title:draft.title,provider:draft.provider,params:JSON.parse(json.value),enabled:draft.enabled,refresh_seconds:Number(draft.refresh_seconds)}})
 if(editor.value==='state')await act('calendar_state',{...common,action:'save',calendar_id:draft.calendar_id,data:{...draft.base,title:draft.title,values:JSON.parse(json.value)}})
 if(editor.value==='document')await act('calendar_data',{action:'set',ref:draft.ref,namespace:draft.namespace,key:draft.key,value:JSON.parse(json.value),expected_version:draft.version})
 editor.value='';await load()
 }catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function sync(row:any){busy.value=true;try{await act('calendar_subscription',{action:'sync',id:row.id});await load()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function setState(row:any,value:string){if(!value||value===row.data.current)return;busy.value=true;try{await act('calendar_state',{action:'set',id:row.id,value});await load()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function remove(){try{if(deleting.value.kind==='document')await act('calendar_data',{action:'delete',ref:deleting.value.ref,namespace:deleting.value.namespace,key:deleting.value.key,expected_version:deleting.value.version});else await act('calendar_manage',{action:'delete',id:deleting.value.id});deleting.value=null;await load()}catch(e:any){error.value=e.message}}
async function importFile(event:Event){const f=(event.target as HTMLInputElement).files?.[0];if(!f)return;busy.value=true;try{await act('calendar_subscription',{action:'import_ics',calendar_id:selected.value||'personal',data:{title:f.name,content:await f.text()}});await load()}catch(e:any){error.value=e.message}finally{busy.value=false;(event.target as HTMLInputElement).value=''}}
function time(value:string){return value.replace('T',' ').replace(/([+-]\d\d:\d\d|Z)$/,'')}
function add(){edit(tab.value==='subscriptions'?'subscription':tab.value==='calendars'?'calendar':tab.value==='data'?'document':tab.value==='states'?'state':'schedule')}
</script>
<template>
<div class="calendar-page">
 <STabs v-model="tab" :items="[{value:'calendar',label:'日历'},{value:'states',label:'状态'},{value:'schedules',label:'日程'},{value:'subscriptions',label:'订阅'},{value:'calendars',label:'日历列表'},{value:'data',label:'资料'}]" />
 <div v-if="error" class="error">{{error}}</div>
 <div class="toolbar"><SSelect v-model="selected"><option value="">全部日历</option><option v-for="row in calendars" :key="row.id" :value="row.id">{{row.data.title||row.id}}</option></SSelect><template v-if="tab==='calendar'"><SButton aria-label="上月" @click="shift(-1)">‹</SButton><SInput v-model="month" type="month"/><SButton aria-label="下月" @click="shift(1)">›</SButton></template><SInput v-if="tab==='data'" v-model="draft.filter" placeholder="对象 ID"/></div>
 <template v-if="tab==='calendar'">
 <div class="month-grid"><span v-for="name in ['一','二','三','四','五','六','日']" :key="name" class="weekday">{{name}}</span>
 <button v-for="(cell,i) in cells" :key="i" class="day-cell" :class="{today:cell?.day===state.today,selected:cell?.day===selectedDay,blank:!cell}" :disabled="!cell" @click="selectedDay=selectedDay===cell?.day?'':cell!.day"><template v-if="cell"><span class="day-number">{{cell.n}}</span><span v-for="item in cell.items.slice(0,3)" :key="item.id" class="day-event">{{item.title}}</span><small v-if="cell.items.length>3">+{{cell.items.length-3}}</small></template></button>
 </div>
 <div class="agenda"><button v-for="item in occurrences" :key="item.id" @click="edit('document',{ref:item.id})"><span>{{time(item.start)}}</span><strong>{{item.title}}</strong><small>{{item.calendar_id}}</small></button><SEmpty v-if="!occurrences.length" /></div>
 </template>
 <div v-else-if="tab==='states'" class="table-scroll"><STable><thead><tr><th>状态</th><th>当前</th><th>切换时间</th><th>下次变动</th><th>操作</th></tr></thead><tbody><tr v-for="row in states" :key="row.id"><td>{{row.data.title}}<small class="cell-sub">{{row.id}}</small></td><td><SSelect :model-value="row.data.current||''" :disabled="busy" :aria-label="'切换'+row.data.title" @change="(e:Event)=>setState(row,(e.target as HTMLSelectElement).value)"><option v-if="!row.data.current" value="">未设置</option><option v-for="(label,key) in row.data.values" :key="key" :value="key">{{label}}</option></SSelect></td><td>{{row.data.since?formatDate(row.data.since):'—'}}</td><td>{{row.data.next_change?time(row.data.next_change):'—'}}</td><td class="row-actions"><SButton @click="edit('state',row)">编辑</SButton><SButton @click="edit('document',{ref:row.id})">资料</SButton><SButton @click="deleting=row">删除</SButton></td></tr></tbody></STable></div>
 <div v-else-if="tab==='schedules'" class="table-scroll"><STable><thead><tr><th>日程</th><th>开始</th><th>重复</th><th>日历</th><th>操作</th></tr></thead><tbody><tr v-for="row in schedules" :key="row.id"><td>{{row.data.title}}<STag v-if="row.data.cancelled" label="已取消"/><small class="cell-sub">{{row.id}}</small></td><td>{{time(row.data.start)}}</td><td>{{({none:'一次',daily:'每日',weekly:'每周',monthly:'每月',yearly:'每年'} as any)[row.data.repeat?.freq||'none']}}</td><td>{{row.calendar_id}}</td><td class="row-actions"><SButton v-if="!row.subscription_id" @click="edit('schedule',row)">编辑</SButton><SButton @click="edit('document',{ref:row.id})">资料</SButton><SButton v-if="!row.subscription_id" @click="deleting=row">删除</SButton></td></tr></tbody></STable></div>
 <div v-else-if="tab==='subscriptions'" class="table-scroll"><STable><thead><tr><th>订阅</th><th>来源</th><th>覆盖</th><th>更新</th><th>状态</th><th>操作</th></tr></thead><tbody><tr v-for="row in subscriptions" :key="row.id"><td>{{row.data.title}}<small class="cell-sub">{{row.id}}</small></td><td>{{state.providers.find((p:any)=>p.id===row.data.provider)?.name||row.data.provider}}</td><td>{{row.data.coverage_start||'—'}}<br>{{row.data.coverage_end||'—'}}</td><td>{{row.data.last_sync?formatDate(row.data.last_sync):'—'}}</td><td><STag :label="row.data.error||(!state.providers.some((p:any)=>p.id===row.data.provider)?'来源不可用':row.data.enabled===false?'停用':'启用')"/></td><td class="row-actions"><SButton :disabled="busy" @click="sync(row)">同步</SButton><SButton @click="edit('subscription',row)">编辑</SButton><SButton @click="edit('document',{ref:row.id})">资料</SButton><SButton @click="deleting=row">删除</SButton></td></tr></tbody></STable></div>
 <div v-else-if="tab==='calendars'" class="table-scroll"><STable><thead><tr><th>日历</th><th>ID</th><th>时区</th><th>操作</th></tr></thead><tbody><tr v-for="row in calendars" :key="row.id"><td>{{row.data.title}}</td><td>{{row.id}}</td><td>{{row.data.timezone}}</td><td class="row-actions"><SButton @click="edit('calendar',row)">编辑</SButton><SButton @click="edit('document',{ref:row.id})">资料</SButton><SButton @click="deleting=row">删除</SButton></td></tr></tbody></STable></div>
 <div v-else-if="tab==='data'" class="table-scroll"><STable><thead><tr><th>对象</th><th>命名空间</th><th>键</th><th>版本</th><th>操作</th></tr></thead><tbody><tr v-for="row in docs" :key="row.ref+row.namespace+row.key"><td>{{row.ref}}</td><td>{{row.namespace}}</td><td>{{row.key}}</td><td>{{row.version}}</td><td class="row-actions"><SButton @click="edit('document',row)">编辑</SButton><SButton @click="deleting={...row,kind:'document'}">删除</SButton></td></tr></tbody></STable></div>
 <div class="floating-actions"><SButton :disabled="busy" aria-label="刷新" @click="load"><UiIcon name="refresh"/></SButton><SButton v-if="tab==='calendar'" @click="edit('document',{ref:'day:'+(selected||'personal')+':'+(selectedDay||state.today)})">日期资料</SButton><SButton v-if="tab==='subscriptions'" @click="file?.click()">导入 ICS</SButton><SButton variant="primary" @click="add"><UiIcon name="plus"/>新增</SButton></div>
 <input ref="file" type="file" accept=".ics,text/calendar" hidden @change="importFile"/>
 <UiModal :open="!!editor" :title="({calendar:'日历',schedule:'日程',subscription:'订阅',state:'状态',document:'资料'} as any)[editor]||''" @close="editor=''">
 <div class="form-stack">
 <template v-if="editor==='document'"><SFormItem label="对象"><SInput v-model="draft.ref"/></SFormItem><SFormItem label="命名空间"><SInput v-model="draft.namespace"/></SFormItem><SFormItem label="键"><SInput v-model="draft.key"/></SFormItem><SFormItem label="内容"><STextarea v-model="json" :rows="12"/></SFormItem></template>
 <template v-else><SFormItem label="名称"><SInput v-model="draft.title"/></SFormItem><SFormItem v-if="editor!=='calendar'" label="日历"><SSelect v-model="draft.calendar_id" :disabled="!!draft.id"><option v-for="row in calendars" :key="row.id" :value="row.id">{{row.data.title}}</option></SSelect></SFormItem>
 <SFormItem v-if="editor!=='subscription'&&editor!=='state'" label="时区"><SInput v-model="draft.timezone"/></SFormItem>
 <template v-if="editor==='state'"><SFormItem label="可选值 · 值→标题"><STextarea v-model="json" :rows="8"/></SFormItem></template>
 <template v-if="editor==='schedule'"><SFormItem label="开始"><SInput v-model="draft.start"/></SFormItem><SFormItem label="结束"><SInput v-model="draft.end"/></SFormItem><SCheckbox v-model="draft.all_day">全天</SCheckbox><SFormItem label="描述"><STextarea v-model="draft.description"/></SFormItem><SFormItem label="分类"><SInput v-model="draft.category"/></SFormItem><SFormItem label="重复"><SSelect v-model="draft.freq"><option value="none">一次</option><option value="daily">每日</option><option value="weekly">每周</option><option value="monthly">每月</option><option value="yearly">每年</option></SSelect></SFormItem><template v-if="draft.freq!=='none'"><SFormItem label="间隔"><SInput v-model="draft.interval" type="number" min="1"/></SFormItem><div v-if="draft.freq==='weekly'" class="weekdays"><SButton v-for="(name,i) in ['一','二','三','四','五','六','日']" :key="i" :class="{chosen:weekdays.includes(i)}" @click="weekdays=weekdays.includes(i)?weekdays.filter(d=>d!==i):[...weekdays,i]">{{name}}</SButton></div><SFormItem label="次数"><SInput v-model="draft.count" type="number" min="1"/></SFormItem><SFormItem label="截止"><SInput v-model="draft.until" type="date"/></SFormItem></template><SFormItem label="提前提醒 · 分钟"><SInput v-model="draft.reminders" placeholder="5,30"/></SFormItem></template>
 <template v-if="editor==='subscription'"><SFormItem label="来源"><SSelect v-model="draft.provider" @change="onProvider"><option v-for="p in state.providers" :key="p.id" :value="p.id">{{p.name}}</option></SSelect></SFormItem><ProviderParameters :schema="provider?.parameters" v-model="parameters"/><SFormItem label="更新间隔 · 秒"><SInput v-model="draft.refresh_seconds" type="number" min="300"/></SFormItem></template>
 <SCheckbox v-if="editor!=='schedule'&&editor!=='state'" v-model="draft.enabled">启用</SCheckbox></template>
 <div v-if="error" class="error">{{error}}</div></div>
 <template #footer><SButton @click="editor=''">取消</SButton><SButton variant="primary" :disabled="busy" @click="save">保存</SButton></template>
 </UiModal>
 <UiModal :open="!!deleting" title="删除" @close="deleting=null"><strong>{{deleting?.data?.title||deleting?.key||deleting?.id}}</strong><div v-if="error" class="error">{{error}}</div><template #footer><SButton @click="deleting=null">取消</SButton><SButton variant="danger" @click="remove">删除</SButton></template></UiModal>
</div>
</template>
<style scoped>
.toolbar{display:flex;gap:10px;align-items:center;margin:20px 0;flex-wrap:wrap}.toolbar .s-select{min-width:150px}.toolbar .s-input{max-width:200px}.month-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--surface)}.weekday{padding:12px;text-align:center;background:var(--surface-alt);color:var(--muted);font-size:12px}.day-cell{border:0;border-top:1px solid var(--border);border-right:1px solid var(--border);background:var(--surface);color:var(--ink);text-align:left;min-height:108px;padding:9px;display:flex;flex-direction:column;gap:4px;cursor:pointer;transition:background .2s}.day-cell:hover,.day-cell.selected{background:var(--surface-alt)}.day-cell.today .day-number{color:var(--accent);font-weight:700}.day-cell.blank{background:var(--canvas);cursor:default}.day-event{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--accent)}.day-number{font-size:12px}.agenda{display:grid;margin-top:18px;gap:6px}.agenda button{display:flex;gap:15px;text-align:left;padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--ink);cursor:pointer}.agenda button span,.agenda button small{font-size:12px;color:var(--muted)}.agenda button strong{font-size:13px;flex:1}.row-actions{display:flex;gap:6px;flex-wrap:wrap}.form-stack{display:grid;gap:14px}.weekdays{display:flex;gap:5px}.chosen{color:var(--accent);border-color:var(--accent)}.floating-actions{position:fixed;right:28px;bottom:26px;display:flex;gap:8px;z-index:10}.error{color:var(--negative);margin:10px 0}.cell-sub{display:block;font-size:11px;color:var(--muted);margin-top:3px}@media(max-width:700px){.day-cell{min-height:78px;padding:5px}.agenda button{flex-wrap:wrap}.floating-actions{right:15px;bottom:15px}}
</style>
