<script setup lang="ts">
import { request as callApi } from '../client'
import ManagedStamp from '../components/ManagedStamp.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { useConsole } from '../stores/console'
import UiModal from '../components/UiModal.vue'
type Voice = import('../api-schema').components['schemas']['VoiceInfo']
const store=useConsole()
const rows=ref<Voice[]>([]), mainId=ref(''), error=ref(''), busy=ref(false), editing=ref(false)
const editId=ref(''), removing=ref<Voice|null>(null)
const form=reactive({model_id:'',voice_id:''})
const models=computed(()=>store.config?.models.filter(m=>m.capabilities.tts) || [])
const modelName=(id:string)=>models.value.find(m=>m.id===id)?.name || id
const missingMain=computed(()=>!!mainId.value && !rows.value.some(v=>v.id===mainId.value))
async function load() {
  const result=await callApi('get', '/api/v1/speech/voices')
  rows.value=result.items; mainId.value=result.main_voice_id
}
function open(row?:Voice) {
  if(row?.managed_by) return
  editId.value=row?.id || ''; form.model_id=row?.model_id || ''; form.voice_id=row?.voice_id || ''
  error.value=''; editing.value=true
}
async function mutate(operation:()=>Promise<unknown>) {
  if(busy.value) return
  busy.value=true; error.value=''
  try { await operation(); await load() } catch(e) { error.value=String(e) } finally { busy.value=false }
}
async function save() {
  await mutate(async () => {
    if (editId.value) await callApi('put', '/api/v1/speech/voices/{identifier}', { path: { identifier: editId.value }, body: form })
    else await callApi('post', '/api/v1/speech/voices', { body: form })
    editing.value = false
  })
}
async function selectMain(row:Voice) {
  await mutate(()=>callApi('put', '/api/v1/speech/main-voice',{body:{voice_id:row.id}}))
}
async function remove() {
  if(!removing.value) return
  const id=removing.value.id
  await mutate(async()=>{await callApi('delete', '/api/v1/speech/voices/{identifier}', {path:{identifier:id}});removing.value=null})
}
onMounted(()=>load().catch(e=>{error.value=String(e)}))
</script>
<template>
  <Teleport to="body"><div class="floating-actions"><SButton class="button primary" @click="open()">新增手动音色</SButton></div></Teleport>
  <div v-if="error" class="form-error">{{error}}</div>
  <div v-if="missingMain" class="form-error">主音色当前不可用</div>
  <SCard class="surface"><div class="table-scroll"><STable class="data-table">
    <thead><tr><th>主音色</th><th>音色</th><th>模型</th><th>音色 ID</th><th>来源</th><th>状态</th><th>操作</th></tr></thead>
    <tbody><tr v-for="row in rows" :key="row.id">
      <td><input type="radio" name="main-voice" :aria-label="'选择 '+row.name+' 为主音色'" :checked="mainId===row.id" :disabled="busy || !row.available" @change="selectMain(row)" /></td>
      <td>{{row.name}}</td><td>{{modelName(row.model_id)}}</td><td>{{row.voice_id}}</td>
      <td><ManagedStamp v-if="row.managed_by" :owner="row.managed_by" /><span v-else>手动</span></td><td>{{row.available?'可用':row.reason}}</td>
      <td><template v-if="!row.managed_by"><SButton :disabled="busy" @click="open(row)">编辑</SButton><SButton :disabled="busy || row.is_main" @click="removing=row">删除</SButton></template></td>
    </tr><tr v-if="!rows.length"><td colspan="7">暂无音色</td></tr></tbody>
  </STable></div></SCard>
  <UiModal :open="editing" :title="editId?'编辑手动音色':'新增手动音色'" @close="editing=false">
    <SForm :disabled="busy" @submit="save">
      <SFormItem label="模型"><SSelect v-model="form.model_id"><option value="">请选择</option><option v-for="m in models" :key="m.id" :value="m.id">{{m.name || m.model_id}}</option></SSelect></SFormItem>
      <SFormItem label="音色 ID"><SInput v-model="form.voice_id" required /></SFormItem>
      <div v-if="error" class="form-error">{{error}}</div><SButton class="button primary" type="submit">保存</SButton>
    </SForm>
  </UiModal>
  <UiModal :open="!!removing" title="删除手动音色" @close="removing=null"><p>{{removing?.name}}</p><div v-if="error" class="form-error">{{error}}</div><template #footer><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>
</template>
