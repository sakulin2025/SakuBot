<script setup lang="ts">
import ManagedStamp from '../../../components/ManagedStamp.vue'
import { useSystemPanel } from '../panel-api'
import { ref, reactive, onMounted, onUnmounted, formatDate, UiModal } from '../panel-ui'
const panel = useSystemPanel('states'), rows = ref<any[]>([]), query = ref(''), editing = ref(false), editId = ref(''), manual = ref(true), removing = ref<any>(null), error = ref(''), busy = ref(false)
const form = reactive({ name: '', type: 'string', values: '{}', minimum: '', maximum: '', description: '', value: '""', expected_version: undefined as number | undefined })
let loading = false, alive = true, epoch = 0, timer: ReturnType<typeof setTimeout>
async function load() {
  if (loading) return
  loading = true; const version = epoch
  try { const r: any = await panel.coreApi('system-states'); if (alive && version === epoch) rows.value = r.items }
  catch (e: any) { if (alive) error.value = e.message } finally { loading = false }
}
async function poll() { await load(); if (alive) timer = setTimeout(poll, 5000) }
function open(row?: any) {
  editId.value = row?.id || ''; manual.value = !row || row.origin === 'manual'; error.value = ''
  Object.assign(form, { name: row?.name || '', type: row?.type || 'string', values: JSON.stringify(row?.values || {}, null, 2),
    minimum: row?.minimum == null ? '' : String(row.minimum), maximum: row?.maximum == null ? '' : String(row.maximum),
    description: row?.description || '', value: row ? JSON.stringify(row.value, null, 2) : '""', expected_version: row?.version })
  editing.value = true
}
async function mutate(operation: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true; error.value = ''; epoch++
  try { await operation(); await load() } catch (e: any) { error.value = e.message } finally { busy.value = false }
}
async function save() {
  await mutate(async () => {
    const body: any = { value: JSON.parse(form.value), expected_version: form.expected_version }
    if (manual.value) Object.assign(body, { name: form.name, type: form.type, values: JSON.parse(form.values),
      minimum: form.minimum === '' ? null : Number(form.minimum), maximum: form.maximum === '' ? null : Number(form.maximum), description: form.description })
    await panel.coreApi('system-states' + (editId.value ? '/' + encodeURIComponent(editId.value) : ''), body, editId.value ? manual.value ? 'PUT' : 'PATCH' : 'POST')
    editing.value = false
  })
}
async function remove() {
  if (!removing.value) return
  await mutate(async () => { await panel.coreApi('system-states/' + encodeURIComponent(removing.value.id), undefined, 'DELETE'); removing.value = null })
}
onMounted(poll)
onUnmounted(() => { alive = false; clearTimeout(timer) })
</script>
<template>
  <SInput v-model="query" placeholder="搜索状态" />
  <p v-if="error" class="form-error">{{ error }}</p>
  <div class="table-scroll"><STable><thead><tr><th>状态</th><th>ID</th><th>来源</th><th>当前值</th><th>有效性</th><th>访问</th><th>更新时间</th><th>操作</th></tr></thead>
    <tbody><tr v-for="row in rows.filter(r => JSON.stringify(r).toLowerCase().includes(query.toLowerCase()))" :key="row.id">
      <td>{{ row.name }}</td><td>{{ row.id }}</td><td><span v-if="row.origin === 'manual'">手动</span><ManagedStamp v-else :owner="row.owner" /></td>
      <td>{{ row.values?.[row.value] || JSON.stringify(row.value) }}</td><td><STag :label="({valid:'有效',unknown:'未知',unavailable:'不可用'} as any)[row.status]" :status="row.status === 'valid' ? 'enabled' : 'unavailable'" /></td>
      <td>{{ row.access === 'readonly' ? '只读' : '读写' }}</td><td>{{ row.updated_at ? formatDate(row.updated_at) : '—' }}</td>
      <td><SButton :disabled="busy || row.access === 'readonly' || row.status === 'unavailable'" @click="open(row)">{{ row.origin === 'manual' ? '编辑' : '更新值' }}</SButton><SButton v-if="row.origin === 'manual'" :disabled="busy" @click="removing = row">删除</SButton></td>
    </tr><tr v-if="!rows.length"><td colspan="8">暂无状态</td></tr></tbody>
  </STable></div>
  <Teleport to="body"><div class="floating-actions"><SButton variant="primary" @click="open()">新增手动状态</SButton></div></Teleport>
  <UiModal :open="editing" :title="editId ? form.name : '新增手动状态'" @close="!busy && (editing = false)">
    <SForm :disabled="busy" @submit="save">
      <template v-if="manual"><SFormItem label="名称"><SInput v-model="form.name" required /></SFormItem>
        <SFormItem label="类型"><SSelect v-model="form.type"><option value="string">文本</option><option value="number">数值</option><option value="boolean">布尔值</option><option value="json">JSON</option></SSelect></SFormItem>
        <SFormItem label="说明"><STextarea v-model="form.description" :rows="2" /></SFormItem>
        <SFormItem v-if="form.type !== 'json'" label="枚举 JSON"><STextarea v-model="form.values" :rows="3" placeholder='{"on":"开启","off":"关闭"}' /></SFormItem>
        <template v-if="form.type === 'number'"><SFormItem label="最小值"><SInput v-model="form.minimum" type="number" /></SFormItem><SFormItem label="最大值"><SInput v-model="form.maximum" type="number" /></SFormItem></template>
      </template>
      <SFormItem label="状态值 JSON"><STextarea v-model="form.value" :rows="6" /></SFormItem>
      <p v-if="error" class="form-error">{{ error }}</p><SButton variant="primary" type="submit">保存</SButton>
    </SForm>
  </UiModal>
  <UiModal :open="!!removing" title="删除手动状态" @close="!busy && (removing = null)"><p>{{ removing?.name }}</p><p v-if="error" class="form-error">{{ error }}</p><template #footer><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>
</template>
<style scoped>.table-scroll{margin-top:18px;overflow-x:auto}</style>
