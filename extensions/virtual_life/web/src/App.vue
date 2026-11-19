<script setup lang="ts">
import {ref,onMounted,onUnmounted,usePluginHost,PluginWorkbench,UiIcon,UiModal,formatDate,computed} from '@sakubot/ui'
import StateConditions from './StateConditions.vue'
import InnerView from './InnerView.vue'
import FeelingDraft from './FeelingDraft.vue'
import EmotionView from './EmotionView.vue'
import LifeProfileView from './LifeProfileView.vue'
const host=usePluginHost(),tab=ref('overview'),data=ref<any>(null),detail=ref<any>(null),error=ref(''),loading=ref(false),starting=ref(false)
let timer:ReturnType<typeof setInterval>|undefined,alive=true,profileRefresh=0
const kinds:any={explore:'探索',create:'创作',review:'回顾',rest:'休息',schedule:'日程',free:'自由活动',idle:'空闲',exploring:'探索',creating:'创作',reviewing:'回顾',resting:'休息',scheduled:'日程'}
const outcomes:any={reflected:'已反思',unreflected:'未反思',cancelled:'已取消',failed:'失败'}
const sources:any={autonomous:'自主',schedule:'日程',manual:'手动',condition:'状态条件'}
const gates=computed(()=>data.value?[{name:'自主生活',ok:data.value.gate.autonomous_enabled},{name:'活跃时段',ok:data.value.gate.active_hours},{name:'角色档案',ok:!!data.value.life_profile?.initialized},{name:'状态条件',ok:data.value.gate.conditions_ok},{name:'每日额度',ok:data.value.today_count<data.value.daily_limit},{name:'活动空闲',ok:!data.value.pending&&!data.value.job_running}]:[])
async function load() {
  if (loading.value) return
  loading.value = true
  const revision = profileRefresh
  try {
    const result: any = await host.api('dashboard')
    if (alive) {
      if (revision !== profileRefresh) result.life_profile = data.value.life_profile
      data.value = result
      error.value = ''
    }
  } catch (e: any) {
    if (alive) error.value = e.message
  } finally {
    loading.value = false
  }
}
function updateProfile(profile: any) {
  profileRefresh++
  data.value.life_profile = profile
}
async function start(){if(starting.value||!data.value?.life_profile?.initialized)return;starting.value=true;try{const result:any=await host.api('start',{});if(!result.started)host.toast(result.reason,true);await load()}catch(e:any){error.value=e.message}finally{starting.value=false}}
async function diary(row:any){try{const result:any=await host.api('diary/'+encodeURIComponent(row.id));detail.value={title:result.data.title,content:result.data.content,at:result.data.at,id:result.id}}catch(e:any){error.value=e.message}}
function inspect(row:any){detail.value={title:kinds[row.kind]||row.kind,at:row.at,id:row.run_id,content:row.result||row.thought||'',error:row.error,fields:[['来源',sources[row.source]||row.source],['结果',outcomes[row.outcome]||row.outcome],...(row.feeling_status ? [['一次性感受', row.feeling_status === 'guided' ? '原文与内心指引' : '原文直达']] : []),['心情',row.mood??'—'],['精力',row.energy??'—'],['想法',row.thought||'—'],['日记',row.diary_id||'—']]}}
const date=(v:any)=>v?formatDate(v):'—'
onMounted(()=>{load();timer=setInterval(()=>{if(!document.hidden)load()},5000)})
onUnmounted(()=>{alive=false;if(timer)clearInterval(timer)})
</script>
<template>
 <STabs v-model="tab" :items="[{value:'overview',label:'生活概览'},{value:'inner',label:'内心与兴趣'},{value:'emotion',label:'情绪波动'},{value:'profile',label:'性格与目标'},{value:'activities',label:'活动记录'},{value:'diary',label:'日记'},{value:'manage',label:'管理'}]"/>
 <div v-if="error" class="error">{{error}}</div>
 <div v-if="data?.emotion" v-show="tab==='emotion'"><EmotionView :data="data.emotion" @saved="load"/></div>
 <div v-if="data?.life_profile" v-show="tab==='profile'"><LifeProfileView :data="data.life_profile" @updated="updateProfile"/></div>
 <PluginWorkbench v-if="tab==='manage'"/>
 <template v-else-if="data">
 <InnerView v-if="tab==='inner'" :data="data"/>
 <template v-if="tab==='overview'">
 <FeelingDraft :draft="data.feeling_draft" :preparation-error="data.feeling_error" :preparing="data.preparing_feeling" @saved="load"/>
 <StateConditions :config="data.config" :catalog="data.state_catalog||[]"/>
 <div class="metrics"><SCard><span>当前活动</span><strong>{{kinds[data.activity]||data.activity}}</strong><small>{{data.preparing_feeling?'内心正在生成':data.job_running?'副本运行中':data.pending?'等待处理':'空闲'}}</small></SCard><SCard><span>今日自主活动</span><strong>{{data.today_count}} <small>/ {{data.daily_limit}}</small></strong><small>北京时间</small></SCard><SCard><span>下次活动候选</span><strong class="time">{{date(data.next_activity_at)}}</strong><small>{{data.next_activity_at&&data.next_activity_at<=data.server_time?'已到候选时间':'等待'}}</small></SCard><SCard><span>最近反思</span><strong class="time">{{date(data.last_reflect_at)}}</strong><small>{{data.timezone}}</small></SCard></div>
 <SCard class="section"><template #header><strong>内在状态</strong></template><div class="dimensions"><div v-for="row in data.dimensions" :key="row.dimension" class="dimension"><div class="row"><span>{{row.title}}</span><strong>{{row.kind==='text'?'':row.value??'—'}}</strong></div><template v-if="row.kind==='text'"><p>{{row.text||'—'}}</p></template><template v-else><div class="meter"><i :style="{width:Math.max(0,Math.min(100,((row.value??0)-(row.minimum??0))/((row.maximum??100)-(row.minimum??0))*100))+'%'}"/></div><small>{{row.minimum??0}}–{{row.maximum??100}} · {{row.kind==='computed'?'实时计算':date(row.updated)}}</small><p v-if="row.note">{{row.note}}</p></template></div></div></SCard>
 <div class="columns"><SCard class="section"><template #header><strong>运行条件</strong></template><div v-for="gate in gates" :key="gate.name" class="line"><span>{{gate.name}}</span><STag :label="gate.ok?'满足':'未满足'" :status="gate.ok?'enabled':'disabled'"/></div><div class="line"><span>唤醒模式</span><strong>{{data.config.wake_mode==='normal'?'普通唤醒':'虚拟唤醒'}}</strong></div><div class="line"><span>活跃时间</span><strong>{{data.config.active_start}}–{{data.config.active_end}}</strong></div><div class="line"><span>活动间隔</span><strong>{{data.config.interval_minutes}} ± {{data.config.jitter_minutes}} 分钟</strong></div></SCard>
 <SCard class="section"><template #header><strong>当前任务</strong></template><template v-if="data.pending"><div class="line"><span>活动</span><strong>{{kinds[data.pending.kind]}}</strong></div><div class="line"><span>来源</span><strong>{{sources[data.pending.source]}}</strong></div><div class="line"><span>唤醒模式</span><strong>{{data.pending.mode==='virtual'?'虚拟唤醒':'普通唤醒'}}</strong></div><div class="line"><span>开始</span><strong>{{date(data.pending.started)}}</strong></div><p v-if="data.pending.goal" class="text">{{data.pending.goal}}</p><div v-if="data.pending.feeling?.feeling" class="line"><span>此刻感受</span><strong>{{data.pending.feeling.feeling}}</strong></div><div v-if="data.pending.feeling?.action" class="line"><span>现在要做</span><strong>{{data.pending.feeling.action}}</strong></div><div v-if="data.pending.feeling?.first_move" class="line"><span>第一步</span><strong>{{data.pending.feeling.first_move}}</strong></div><div class="line"><span>已等待／执行</span><strong>{{Math.max(0,Math.floor(data.server_time-data.pending.started))}} 秒</strong></div></template><SEmpty v-else/><div v-for="fork in data.forks" :key="fork.id" class="fork"><strong>{{fork.name}}</strong><span>{{fork.id}}</span><span>{{fork.model_name}} · {{fork.persona_name}}</span><STag :label="fork.busy?'运行中':'等待'"/></div></SCard></div>
 <SCard v-if="data.config.life_sketch" class="section"><template #header><strong>生活侧写</strong></template><p class="text">{{data.config.life_sketch}}</p></SCard>
 <SCard class="section"><template #header><strong>最近活动</strong></template><div v-for="(row,i) in data.activities.slice(0,5)" :key="row.uid||i" class="recent" @click="inspect(row)"><span>{{date(row.at)}}</span><strong>{{kinds[row.kind]||row.kind}}</strong><STag :label="outcomes[row.outcome]||row.outcome"/><small>{{row.thought||row.error||row.result||'—'}}</small></div><SEmpty v-if="!data.activities.length"/></SCard>
 </template>
 <div v-if="tab==='activities'" class="table-scroll"><STable><thead><tr><th>时间</th><th>活动</th><th>来源</th><th>结果</th><th>心情／精力</th><th>想法</th><th></th></tr></thead><tbody><tr v-for="(row,i) in data.activities" :key="row.uid||i"><td>{{date(row.at)}}</td><td>{{kinds[row.kind]||row.kind}}</td><td>{{sources[row.source]||row.source}}</td><td><STag :label="outcomes[row.outcome]||row.outcome"/></td><td>{{row.mood??'—'}} / {{row.energy??'—'}}</td><td class="preview">{{row.thought||row.error||'—'}}</td><td><SButton @click="inspect(row)">详情</SButton></td></tr></tbody></STable><SEmpty v-if="!data.activities.length"/></div>
 <div v-if="tab==='diary'" class="diaries"><SCard v-for="row in data.diaries" :key="row.id" class="diary" @click="diary(row)"><strong>{{row.title}}</strong><small>{{date(row.at)}}</small><p>{{row.preview}}</p><SButton @click.stop="diary(row)">全文</SButton></SCard><SEmpty v-if="!data.diaries.length"/></div>
 </template>
 <SEmpty v-else/>
 <div class="floating-actions"><SButton variant="primary" :loading="starting" :disabled="!data?.life_profile?.initialized||data.job_running||!!data.pending||!data.gate.conditions_ok" @click="start">开始活动</SButton><SButton :disabled="loading" aria-label="刷新" @click="load"><UiIcon name="refresh"/></SButton></div>
 <UiModal :open="!!detail" :title="detail?.title||'详情'" wide @close="detail=null"><template v-if="detail"><div class="line"><span>时间</span><span>{{date(detail.at)}}</span></div><div v-if="detail.id" class="line"><span>ID</span><span>{{detail.id}}</span></div><div v-for="[name,value] in detail.fields||[]" :key="name" class="line"><span>{{name}}</span><span>{{value}}</span></div><p v-if="detail.error" class="error">{{detail.error}}</p><pre class="text">{{detail.content||'—'}}</pre></template></UiModal>
</template>
<style scoped>
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:20px 0}.metrics :deep(.s-card-body){display:flex;flex-direction:column;gap:12px}.metrics span,small{color:var(--muted);font-size:12px}.metrics strong{font-size:25px}.metrics .time{font-size:15px}.section{margin:16px 0}.dimensions{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:24px}.row,.line{display:flex;justify-content:space-between;gap:16px}.line{padding:11px 0;border-bottom:1px solid var(--border);font-size:13px}.line>span:last-child{text-align:right;overflow-wrap:anywhere}.dimension p,.text{white-space:pre-wrap;overflow-wrap:anywhere;font-family:inherit;line-height:1.7;font-size:13px}.dimension p{margin:10px 0}.meter{height:7px;background:var(--surface-alt);border-radius:8px;overflow:hidden;margin:12px 0}.meter i{display:block;height:100%;background:var(--accent);transition:width .5s}.columns{display:grid;grid-template-columns:1fr 1fr;gap:16px}.fork{display:grid;gap:8px;padding:15px 0;font-size:12px}.fork span{color:var(--muted)}.recent{display:flex;align-items:center;gap:14px;padding:12px 0;cursor:pointer;border-bottom:1px solid var(--border);font-size:12px}.recent small{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.preview{max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.diaries{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px;margin-top:20px}.diary{cursor:pointer}.diary small{display:block;margin:12px 0}.diary p{line-height:1.6;font-size:13px;white-space:pre-wrap}.floating-actions{position:fixed;bottom:25px;right:26px;z-index:10;display:flex;gap:8px}.error{color:var(--negative)}@media(max-width:950px){.metrics{grid-template-columns:repeat(2,1fr)}.dimensions{grid-template-columns:repeat(2,1fr)}}@media(max-width:600px){.columns,.dimensions{grid-template-columns:1fr}.recent{flex-wrap:wrap}}
</style>
