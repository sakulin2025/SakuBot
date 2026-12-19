<script setup lang="ts">
import { nextTick } from 'vue'
import { useSystemPanel } from '../panel-api'
import { ref, reactive, computed, onMounted, onUnmounted, UiModal, formatDate } from '../panel-ui'

interface ServiceKey {
  id: string
  name: string
  prefix: string
  created: number
}

const panel = useSystemPanel('apis')
const query = ref(''), error = ref(''), busy = ref(false)
const catalog = ref<{ items: any[]; states: any[]; keys: ServiceKey[]; settings: { base_url: string } }>({
  items: [], states: [], keys: [], settings: { base_url: '' },
})
const editing = ref(false), editId = ref(''), removing = ref<any>(null), detail = ref<any>(null), detailTab = ref('documentation')
const keyManagerOpen = ref(false)
const keyView = ref<'list' | 'edit' | 'delete' | 'reveal'>('list')
const selectedKey = ref<ServiceKey | null>(null)
const keyName = ref(''), revealed = ref('')
const keyNameInput = ref<{ focus: () => void }>()
const keyTitle = computed(() => ({
  list: '管理 API Key',
  edit: selectedKey.value ? '修改 Key 名称' : '新增 API Key',
  delete: '确认删除 API Key',
  reveal: 'API Key · 仅显示一次',
})[keyView.value])
const settingsOpen = ref(false), baseUrl = ref('')
const form = reactive<any>({})
const responseText = ref('{}')
const modes: Record<string, string> = { event: '发送事件', state_update: '更新状态', state_query: '查询状态', handler: '插件处理' }
const allowed = computed(() => form.mode === 'state_query' ? ['GET'] : form.mode === 'state_update' ? ['POST', 'PUT', 'PATCH'] : ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
const rows = computed(() => catalog.value.items.filter((r: any) => JSON.stringify(r).toLowerCase().includes(query.value.toLowerCase())))
const json = (value: unknown) => JSON.stringify(value, null, 2)
let alive = true, epoch = 0, timer: ReturnType<typeof setTimeout>
let loading: Promise<void> | undefined
function load(force = false) {
  if (loading && !force) return loading
  const version = ++epoch
  const request = panel.coreApi<typeof catalog.value>('service-endpoints').then(next => {
    if (alive && version === epoch) catalog.value = next
  }).catch((exc: unknown) => {
    if (alive && version === epoch) error.value = exc instanceof Error ? exc.message : '加载失败'
  }).finally(() => {
    if (loading === request) loading = undefined
  })
  loading = request
  return request
}
async function poll() { if (!busy.value) await load(); if (alive) timer = setTimeout(poll, 5000) }
async function mutate(operation: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true; error.value = ''; epoch++
  try { await operation(); await load(true) } catch (e: any) { error.value = e.message }
  finally { busy.value = false }
}
const action = (body: any) => panel.coreApi<any>('service-endpoints/actions', body)
function open(row?: any) {
  editId.value = row?.id || ''; error.value = ''
  Object.assign(form, { name: '', path: '', description: '', mode: 'event', methods: ['POST'], enabled: true,
    require_api_key: true, response_mode: 'immediate', timeout: 10, response_status: 202, state_id: '', state_ids: [] }, row || {})
  form.methods = [...form.methods]; form.state_ids = [...form.state_ids]
  responseText.value = json(row?.response ?? { status: 'accepted' }); editing.value = true
}
function selectMethod(method: string, checked: boolean) {
  form.methods = checked ? [...new Set([...form.methods, method])] : form.methods.filter((m: string) => m !== method)
}
function selectState(id: string, checked: boolean) {
  form.state_ids = checked ? [...new Set([...form.state_ids, id])] : form.state_ids.filter((s: string) => s !== id)
}
async function save() {
  await mutate(async () => {
    const values: any = {}
    for (const k of ['name', 'path', 'description', 'mode', 'enabled', 'require_api_key', 'response_mode', 'state_id', 'state_ids']) values[k] = form[k]
    values.methods = form.mode === 'state_query' ? ['GET'] : form.methods.filter((m: string) => allowed.value.includes(m))
    values.timeout = Number(form.timeout); values.response_status = Number(form.response_status); values.response = JSON.parse(responseText.value)
    await action({ action: editId.value ? 'update' : 'create', id: editId.value, values }); editing.value = false
  })
}
async function toggle(row: any, key: string, value: boolean) {
  await mutate(() => action({ action: 'update', id: row.id, values: { [key]: value } }))
}
async function inspect(row: any) {
  try { detail.value = await action({ action: 'get', id: row.id }); detailTab.value = 'documentation' }
  catch (e: any) { error.value = e.message }
}
function resetKeyView() {
  selectedKey.value = null
  keyName.value = ''
  revealed.value = ''
  error.value = ''
  keyView.value = 'list'
}
function openKeyManager() {
  resetKeyView()
  keyManagerOpen.value = true
  void load()
}
function closeKeyManager() {
  if (busy.value) return
  resetKeyView()
  keyManagerOpen.value = false
}
function openKey(row?: ServiceKey) {
  selectedKey.value = row ?? null
  keyName.value = row?.name ?? ''
  error.value = ''
  keyView.value = 'edit'
  void nextTick(() => keyNameInput.value?.focus())
}
function confirmKeyRemoval(row: ServiceKey) {
  selectedKey.value = row
  error.value = ''
  keyView.value = 'delete'
}
async function saveKey() {
  await mutate(async () => {
    const id = selectedKey.value?.id
    const result = await panel.coreApi<{ key?: string }>('service-endpoints/keys' + (id ? '/' + encodeURIComponent(id) : ''),
      { name: keyName.value }, id ? 'PUT' : 'POST')
    resetKeyView()
    if (result.key) {
      revealed.value = result.key
      keyView.value = 'reveal'
    }
  })
}
async function removeKey() {
  const id = selectedKey.value?.id
  if (!id) return
  await mutate(async () => {
    await panel.coreApi('service-endpoints/keys/' + encodeURIComponent(id), undefined, 'DELETE')
    resetKeyView()
  })
}
async function remove() {
  if (!removing.value) return
  await mutate(async () => {
    await action({ action: 'delete', id: removing.value.id })
    removing.value = null
  })
}
async function copy(value: string) {
  try { await navigator.clipboard.writeText(value); panel.toast('已复制') } catch { panel.toast('复制失败，请手动复制', true) }
}
async function download() {
  try {
    const data = await panel.coreApi('service-endpoints/openapi.json')
    const url = URL.createObjectURL(new Blob([json(data)], { type: 'application/json' }))
    const link = document.createElement('a'); link.href = url; link.download = 'sakubot-openapi.json'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 30000)
  } catch (e: any) { error.value = e.message }
}
async function saveSettings() {
  await mutate(async () => { await panel.coreApi('service-endpoints/settings', { base_url: baseUrl.value }, 'PUT'); settingsOpen.value = false })
}
onMounted(poll)
onUnmounted(() => { alive = false; clearTimeout(timer) })
</script>

<template>
  <p v-if="error && !keyManagerOpen" class="form-error">{{ error }}</p>
  <SCard>
    <div class="table-toolbar"><SInput v-model="query" placeholder="搜索端点" /></div>
    <div class="table-scroll"><STable><thead><tr><th>名称</th><th>模式</th><th>方法 / 路径</th><th>来源</th><th>响应</th><th>启用</th><th>API Key</th><th>操作</th></tr></thead>
      <tbody><tr v-for="row in rows" :key="row.id">
        <td>{{ row.name }}</td><td>{{ modes[row.mode] }}</td><td><div>{{ row.methods.join(' / ') }}</div><code>{{ row.route }}</code></td>
        <td>{{ row.managed_by ? row.managed_by + ' · 自管理' : '手动' }}</td>
        <td>{{ row.mode === 'event' ? row.response_mode === 'wait' ? '等待 · ' + row.timeout + ' 秒' : '立即响应' : row.mode === 'handler' ? '插件响应' : '状态结果' }}</td>
        <td><SSwitch :model-value="row.enabled" :disabled="busy || !!row.managed_by" :aria-label="row.name + ' 启用'" @update:model-value="v => toggle(row, 'enabled', v)" /></td>
        <td><SSwitch :model-value="row.require_api_key" :disabled="busy || !!row.managed_by" :aria-label="row.name + ' API Key 验权'" @update:model-value="v => toggle(row, 'require_api_key', v)" /></td>
        <td><SButton @click="inspect(row)">详情</SButton><template v-if="!row.managed_by"><SButton :disabled="busy" @click="open(row)">编辑</SButton><SButton :disabled="busy" @click="removing = row">删除</SButton></template></td>
      </tr><tr v-if="!rows.length"><td colspan="8">暂无端点</td></tr></tbody>
    </STable></div>
  </SCard>
  <Teleport to="body"><div class="floating-actions">
    <SButton :disabled="busy" @click="openKeyManager">管理 API Key</SButton>
    <SButton @click="baseUrl = catalog.settings.base_url; settingsOpen = true">对外地址</SButton>
    <SButton @click="download">导出 OpenAPI</SButton>
    <SButton variant="primary" @click="open()">新增端点</SButton>
  </div></Teleport>
  <UiModal :open="editing" :title="editId ? '编辑端点' : '新增端点'" @close="!busy && (editing = false)">
    <SForm :disabled="busy" @submit="save">
      <SFormItem label="名称"><SInput v-model="form.name" required /></SFormItem>
      <SFormItem label="路径"><SInput v-model="form.path" placeholder="example/callback" required /></SFormItem>
      <SFormItem label="模式"><SSelect v-model="form.mode"><option value="event">发送事件</option><option value="state_update">更新状态</option><option value="state_query">查询状态</option></SSelect></SFormItem>
      <SFormItem label="方法"><div class="choices"><label v-for="method in allowed" :key="method"><SCheckbox :model-value="form.mode === 'state_query' || form.methods.includes(method)" :disabled="form.mode === 'state_query'" @update:model-value="v => selectMethod(method, v)" />{{ method }}</label></div></SFormItem>
      <SFormItem label="说明"><STextarea v-model="form.description" :rows="2" /></SFormItem>
      <div class="choices"><label><SCheckbox v-model="form.enabled" />启用</label><label><SCheckbox v-model="form.require_api_key" />需要 API Key</label></div>
      <template v-if="form.mode === 'event'">
        <SFormItem label="响应策略"><SSelect v-model="form.response_mode"><option value="immediate">立即响应</option><option value="wait">等待业务响应</option></SSelect></SFormItem>
        <SFormItem v-if="form.response_mode === 'wait'" label="等待秒数"><SInput v-model="form.timeout" type="number" min="0.1" max="300" step="0.1" /></SFormItem>
        <template v-else><SFormItem label="响应状态码"><SInput v-model="form.response_status" type="number" min="200" max="299" /></SFormItem><SFormItem label="固定响应 JSON"><STextarea v-model="responseText" :rows="5" /></SFormItem></template>
      </template>
      <SFormItem v-if="form.mode === 'state_update'" label="手动状态"><SSelect v-model="form.state_id"><option value="">请选择</option><option v-for="s in catalog.states.filter((s: any) => s.origin === 'manual')" :key="s.id" :value="s.id">{{ s.name }} · {{ s.id }}</option></SSelect></SFormItem>
      <SFormItem v-if="form.mode === 'state_query'" label="查询状态"><div class="state-choices"><label v-for="s in catalog.states" :key="s.id"><SCheckbox :model-value="form.state_ids.includes(s.id)" @update:model-value="v => selectState(s.id, v)" />{{ s.name }} · {{ s.id }}</label></div></SFormItem>
      <p v-if="error" class="form-error">{{ error }}</p><SButton type="submit" variant="primary">保存</SButton>
    </SForm>
  </UiModal>
  <UiModal :open="!!detail" :title="detail?.name || '端点详情'" @close="detail = null">
    <template v-if="detail"><div class="table-toolbar"><code class="endpoint-url">{{ detail.url }}</code><SButton @click="copy(detail.url)">复制地址</SButton></div>
      <SFormItem v-if="detail.source" label="事件来源"><code>{{ detail.source }}</code><SButton @click="copy(detail.source)">复制</SButton></SFormItem>
      <STabs v-model="detailTab" variant="segmented" :items="[{ value: 'documentation', label: 'API 文档' }, { value: 'requests', label: '最近请求' }]" />
      <STextarea :model-value="json(detailTab === 'documentation' ? detail.documentation : detail.requests)" :rows="20" readonly />
    </template>
  </UiModal>
  <UiModal :open="keyManagerOpen" :title="keyTitle" wide @close="closeKeyManager">
    <p v-if="keyManagerOpen && error" class="key-error" role="alert">{{ error }}</p>
    <div v-if="keyView === 'list'" class="table-scroll">
      <STable>
        <thead><tr><th>名称</th><th>标识</th><th>创建时间</th><th>有效期</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="row in catalog.keys" :key="row.id">
            <td>{{ row.name }}</td><td><code>{{ row.prefix }}…</code></td><td>{{ formatDate(row.created) }}</td><td>永久</td>
            <td class="key-row-actions">
              <SButton :disabled="busy" @click="openKey(row)">改名</SButton>
              <SButton :disabled="busy" @click="confirmKeyRemoval(row)">删除</SButton>
            </td>
          </tr>
          <tr v-if="!catalog.keys.length"><td colspan="5">暂无 API Key</td></tr>
        </tbody>
      </STable>
    </div>
    <SForm v-else-if="keyView === 'edit'" id="service-key-form" :disabled="busy" @submit="saveKey">
      <SFormItem label="名称" for="service-key-name">
        <SInput id="service-key-name" ref="keyNameInput" v-model="keyName" :maxlength="100" required />
      </SFormItem>
    </SForm>
    <STextarea v-else-if="keyView === 'reveal'" :model-value="revealed" aria-label="新建的 API Key" readonly :rows="3" />
    <p v-else>{{ selectedKey?.name }}</p>
    <template #footer>
      <template v-if="keyView === 'list'">
        <SButton :disabled="busy" @click="closeKeyManager">关闭</SButton>
        <SButton variant="primary" :disabled="busy" @click="openKey()">新增 API Key</SButton>
      </template>
      <template v-else-if="keyView === 'edit'">
        <SButton :disabled="busy" @click="resetKeyView">取消</SButton>
        <SButton type="submit" form="service-key-form" variant="primary" :loading="busy">保存</SButton>
      </template>
      <template v-else-if="keyView === 'reveal'">
        <SButton @click="copy(revealed)">复制</SButton>
        <SButton variant="primary" :disabled="busy" @click="resetKeyView">完成</SButton>
      </template>
      <template v-else>
        <SButton :disabled="busy" @click="resetKeyView">取消</SButton>
        <SButton variant="danger" :loading="busy" @click="removeKey">确认删除</SButton>
      </template>
    </template>
  </UiModal>
  <UiModal :open="!!removing" title="确认删除" @close="!busy && (removing = null)"><p>{{ removing?.name }}</p><p v-if="error" class="form-error">{{ error }}</p><template #footer><SButton :disabled="busy" @click="remove">确认删除</SButton></template></UiModal>
  <UiModal :open="settingsOpen" title="对外地址" @close="!busy && (settingsOpen = false)"><SForm :disabled="busy" @submit="saveSettings"><SFormItem label="SakuBot 基础地址"><SInput v-model="baseUrl" placeholder="https://sakubot.example.com" /></SFormItem><p v-if="error" class="form-error">{{ error }}</p><SButton type="submit" variant="primary">保存</SButton></SForm></UiModal>
</template>
<style scoped>
.choices{display:flex;flex-wrap:wrap;gap:12px;margin:12px 0}.choices label,.state-choices label{display:flex;align-items:center;gap:7px}.state-choices{display:grid;gap:10px;max-height:240px;overflow:auto}.endpoint-url{overflow-wrap:anywhere;min-width:0}code{font-size:12px}.table-scroll{overflow-x:auto}
.key-error { margin: 0 0 12px; color: var(--negative); }
.key-row-actions { white-space: nowrap; }
.key-row-actions > .s-button + .s-button { margin-inline-start: 6px; }
</style>
