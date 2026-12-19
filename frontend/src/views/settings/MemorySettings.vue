<script setup lang="ts">
import { useSystemPanel } from '../system/panel-api'
import { ref, reactive, computed, onMounted, UiIcon, UiBadge, UiModal, UiEmpty, formatDate } from '../system/panel-ui'
import type { Memory } from '../system/panel-ui'
import { settingsChanges, useSettingsSave } from './auto-save'

interface MemoryOptions {
  model_id: string
  auto_memory: boolean
  auto_recall: boolean
  recall_limit: number
  min_score: number
}

interface MemoryConfiguration extends MemoryOptions {
  ready: boolean
  indexed: number
  total: number
}

interface MemoryPage {
  items: Memory[]
  total: number
  page: number
}

const panel = useSystemPanel('memory')
const { register, saveNow } = useSettingsSave()
const pageSize = 10
const page = ref(1)
const rows = ref<Memory[]>([])
const total = ref(0)
const searchResults = ref<Memory[] | null>(null)
const query = ref('')
const loading = ref(false)
let listRequest = 0

const count = computed(() => searchResults.value?.length ?? total.value)
const pages = computed(() => Math.max(1, Math.ceil(count.value / pageSize)))
const visibleRows = computed(() => {
  const start = (page.value - 1) * pageSize
  return searchResults.value?.slice(start, start + pageSize) ?? rows.value
})

const settings = reactive<MemoryOptions>({
  model_id: '',
  auto_memory: true,
  auto_recall: true,
  recall_limit: 5,
  min_score: 0.3,
})
const settingKeys = Object.keys(settings) as (keyof MemoryOptions)[]
const configuration = ref<MemoryConfiguration>()
const models = ref<{ id: string; name: string; provider: string; dimensions: number; features: string }[]>([])
const settingsLoading = ref(false)
const savingSettings = ref(false)
let settingsVersion = 0
const ready = computed(() => !!configuration.value?.ready)
const confirming = ref(false)
const confirmingDirect = ref(false)
const approvedModel = ref<{ id: string; reuse: boolean }>()
const canReuseVectors = computed(() => {
  const previous = models.value.find((model) => model.id === configuration.value?.model_id)
  const next = models.value.find((model) => model.id === settings.model_id)
  return !!previous && !!next && previous.id !== next.id && previous.features === next.features
})

const saving = ref(false)
const editing = ref(false)
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const deleting = ref<Memory | null>(null)
const draft = reactive({ key: '', text: '', source: 'dashboard' })

async function loadPage(nextPage: number) {
  const request = ++listRequest
  loading.value = true
  try {
    const result = await panel.api<MemoryPage>('memories?' + new URLSearchParams({
      page: String(nextPage),
      limit: String(pageSize),
    }))
    if (request !== listRequest) return
    rows.value = result.items
    total.value = result.total
    searchResults.value = null
    page.value = result.page
  } catch {
    if (request === listRequest) panel.toast('记忆列表加载失败', true)
  } finally {
    if (request === listRequest) loading.value = false
  }
}

async function search() {
  if (loading.value) return
  const text = query.value.trim()
  if (!text) return loadPage(1)
  if (!ready.value) return
  const request = ++listRequest
  loading.value = true
  try {
    const result = await panel.api<Memory[]>('search', { query: text, limit: 20 })
    if (request !== listRequest) return
    searchResults.value = result
    page.value = 1
  } catch (error) {
    if (request === listRequest) panel.toast(error instanceof Error ? error.message : '检索失败', true)
  } finally {
    if (request === listRequest) loading.value = false
  }
}

function turnPage(nextPage: number) {
  if (loading.value || nextPage === page.value || nextPage < 1 || nextPage > pages.value) return
  if (searchResults.value !== null) page.value = nextPage
  else void loadPage(nextPage)
}

function showAll() {
  query.value = ''
  return loadPage(1)
}

function applyConfiguration(next: MemoryConfiguration, previous = configuration.value) {
  Object.assign(settings, Object.fromEntries(settingKeys
    .filter(key => !previous || settings[key] === previous[key])
    .map(key => [key, next[key]])))
  configuration.value = next
}

async function loadSettings() {
  if (settingsLoading.value || savingSettings.value) return
  const version = settingsVersion
  settingsLoading.value = true
  try {
    const [next, choices] = await Promise.all([
      panel.api<MemoryConfiguration>('settings'),
      panel.api<typeof models.value>('models'),
    ])
    if (version === settingsVersion) applyConfiguration(next)
    models.value = choices
  } catch {
    panel.toast('记忆设置加载失败', true)
  } finally {
    settingsLoading.value = false
  }
}

function refresh(nextPage = page.value) {
  const list = searchResults.value === null ? loadPage(nextPage) : showAll()
  return Promise.all([list, loadSettings()])
}

function settingsDraft() {
  const saved = configuration.value
  if (!saved) return null
  const changes = settingsChanges(settings, saved)
  const approval = approvedModel.value
  if (saved.total > 0 && approval?.id !== changes.model_id) delete changes.model_id
  if (!Object.keys(changes).length) return null
  return { ...changes, ...(approval?.reuse && changes.model_id === approval.id ? { reuse_vectors: true } : {}) }
}

register(settingsDraft, async (changes) => {
  const saved = configuration.value!
  const approval = approvedModel.value
  settingsVersion++
  savingSettings.value = true
  try {
    const next = await panel.api<MemoryConfiguration>('settings', changes, 'PATCH')
    applyConfiguration(next, { ...saved, ...changes })
    if (approval?.id === changes.model_id && approvedModel.value === approval) approvedModel.value = undefined
  } finally {
    savingSettings.value = false
  }
}, () => {
  if (!Number.isInteger(settings.recall_limit) || settings.recall_limit < 1 || settings.recall_limit > 20) return '召回条数应为 1 至 20 的整数'
  if (!Number.isFinite(settings.min_score) || settings.min_score < -1 || settings.min_score > 1) return '最低相似度应在 −1 至 1 之间'
  return ''
})

function selectModel(id: string) {
  approvedModel.value = undefined
  settings.model_id = id
  if (configuration.value && id !== configuration.value.model_id && configuration.value.total > 0) confirming.value = true
}

function cancelModel() {
  settings.model_id = configuration.value?.model_id ?? ''
  confirming.value = false
}

function confirmModel(reuse = false) {
  approvedModel.value = { id: settings.model_id, reuse }
  confirmingDirect.value = false
  confirming.value = false
  void saveNow()
}

async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value = true
  try {
    await panel.upload('document?name=' + encodeURIComponent(file.name), file)
    await refresh(1)
    panel.toast('已导入')
  } catch (error) {
    panel.toast(error instanceof Error ? error.message : '导入失败', true)
  } finally {
    uploading.value = false
    input.value = ''
  }
}

function edit(row?: Memory) {
  Object.assign(draft, row || { key: '', text: '', source: 'dashboard' })
  editing.value = true
}

async function save() {
  saving.value = true
  try {
    const { key, text, source } = draft
    await panel.api('memories', { key, text, source })
    editing.value = false
    await refresh(1)
    panel.toast('已保存')
  } catch {
    panel.toast('保存失败', true)
  } finally {
    saving.value = false
  }
}

async function remove() {
  if (!deleting.value) return
  saving.value = true
  try {
    await panel.api('memories', { key: deleting.value.key, delete: true })
    deleting.value = null
    await refresh()
    panel.toast('已删除')
  } catch {
    panel.toast('删除失败', true)
  } finally {
    saving.value = false
  }
}

onMounted(() => { void refresh(1) })
</script>

<template>
  <div class="memory-panel">
    <SCard title="记忆设置" :loading="settingsLoading && !configuration">
      <template #actions>
        <UiBadge
          :status="ready ? 'online' : 'offline'"
          :label="ready ? `已索引 ${configuration?.indexed}/${configuration?.total}` : '待配置'"
        />
      </template>
      <SForm
        id="memory-settings"
        :disabled="!configuration"
        @submit="saveNow"
      >
        <div class="memory-fields">
          <SFormItem label="向量模型" for="memory-model">
            <SSelect id="memory-model" :model-value="settings.model_id" :disabled="savingSettings" @update:model-value="selectModel">
              <option value="">请选择</option>
              <option v-if="settings.model_id && !models.some((model) => model.id === settings.model_id)" :value="settings.model_id">当前模型不可用</option>
              <option v-for="model in models" :key="model.id" :value="model.id">
                {{ model.name }} · {{ model.provider }} · {{ model.dimensions }} 维
              </option>
            </SSelect>
          </SFormItem>
          <div class="settings-row">
            <label id="memory-auto-label">自动记忆</label>
            <SSwitch v-model="settings.auto_memory" aria-labelledby="memory-auto-label" />
          </div>
          <div class="settings-row">
            <label id="memory-recall-label">自动召回记忆</label>
            <SSwitch v-model="settings.auto_recall" aria-labelledby="memory-recall-label" />
          </div>
          <div class="form-row">
            <SFormItem v-if="settings.auto_recall" label="召回条数" for="memory-recall-limit">
              <SInput id="memory-recall-limit" v-model.number="settings.recall_limit" type="number" min="1" max="20" required />
            </SFormItem>
            <SFormItem label="最低相似度" for="memory-min-score">
              <SInput id="memory-min-score" v-model.number="settings.min_score" type="number" min="-1" max="1" step="0.01" required />
            </SFormItem>
          </div>
        </div>
      </SForm>
    </SCard>

    <SCard title="记忆项目" :loading="loading">
      <template #actions>
        <SButton icon="upload" :disabled="!ready || uploading" @click="fileInput?.click()">上传文档</SButton>
        <input ref="fileInput" type="file" accept=".txt,.md,.pdf,.docx" hidden @change="upload" />
        <SButton icon="plus" variant="primary" :disabled="!ready" @click="edit()">新增记忆</SButton>
      </template>
      <div class="memory-toolbar">
        <form class="memory-search" @submit.prevent="search">
          <SInput v-model="query" placeholder="语义搜索记忆" aria-label="搜索记忆" />
          <SButton type="submit" icon="search" :disabled="loading || (!ready && !!query.trim())">搜索</SButton>
        </form>
        <SButton v-if="searchResults !== null" size="small" @click="showAll">查看全部</SButton>
        <SButton class="icon-button" aria-label="刷新" :disabled="loading || settingsLoading || savingSettings" @click="refresh()">
          <UiIcon name="refresh" :class="{ spinning: loading }" :size="17" />
        </SButton>
      </div>
      <div v-if="visibleRows.length" class="table-scroll">
        <STable class="memory-table" role="table">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col">名称</th>
              <th role="columnheader" scope="col">内容</th>
              <th role="columnheader" scope="col">更新时间</th>
              <th role="columnheader" scope="col" class="align-right">操作</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            <tr v-for="row in visibleRows" :key="row.key" class="memory-row" role="row">
              <td class="memory-name" role="cell"><strong>{{ row.key }}</strong></td>
              <td class="content-cell memory-summary" role="cell">{{ row.text.slice(0, 120) }}</td>
              <td class="nowrap memory-updated" role="cell">{{ formatDate(row.updated) }}</td>
              <td class="memory-actions" role="cell">
                <div class="row-actions">
                  <SButton class="icon-button" aria-label="编辑" @click="edit(row)">
                    <UiIcon name="edit" :size="16" />
                  </SButton>
                  <SButton class="icon-button danger-text" aria-label="删除" @click="deleting = row">
                    <UiIcon name="trash" :size="16" />
                  </SButton>
                </div>
              </td>
            </tr>
          </tbody>
        </STable>
      </div>
      <UiEmpty v-else :label="loading ? '加载中' : searchResults !== null ? '暂无匹配记忆' : '暂无记忆'" />
      <nav v-if="count" class="pagination" aria-label="记忆项目分页">
        <span aria-live="polite">共 {{ count }} 条 · 每页 {{ pageSize }} 条</span>
        <div>
          <SButton size="small" :disabled="loading || page === 1" @click="turnPage(1)">首页</SButton>
          <SButton class="icon-button" aria-label="上一页" :disabled="loading || page === 1" @click="turnPage(page - 1)">
            <UiIcon name="left" :size="17" />
          </SButton>
          <span aria-live="polite">{{ page }} / {{ pages }}</span>
          <SButton class="icon-button" aria-label="下一页" :disabled="loading || page === pages" @click="turnPage(page + 1)">
            <UiIcon name="right" :size="17" />
          </SButton>
          <SButton size="small" :disabled="loading || page === pages" @click="turnPage(pages)">末页</SButton>
        </div>
      </nav>
    </SCard>

    <UiModal :open="confirming" title="确认切换向量模型" @close="cancelModel">
      <p>切换后需要重新建立全部记忆和文档的向量索引，可能产生模型调用费用；重建期间检索结果可能不完整。原有内容会保留。</p>
      <template #footer>
        <SButton @click="cancelModel">取消</SButton>
        <SButton v-if="canReuseVectors" :disabled="savingSettings" @click="confirmingDirect = true">直接更换</SButton>
        <SButton variant="primary" :loading="savingSettings" @click="confirmModel()">重建索引</SButton>
      </template>
    </UiModal>
    <UiModal :open="confirmingDirect" title="确认直接更换" @close="confirmingDirect = false">
      <p>将沿用已有向量索引，不会重新生成向量。更换前后的模型基础特征一致，请在确认他们是相同模型的前提下再选择“直接更换”。</p>
      <template #footer>
        <SButton @click="confirmingDirect = false">取消</SButton>
        <SButton variant="primary" :loading="savingSettings" @click="confirmModel(true)">直接更换</SButton>
      </template>
    </UiModal>
    <UiModal :open="editing" title="记忆" @close="editing = false">
      <SForm id="memory-form" class="form-stack" :disabled="saving" @submit="save">
        <SFormItem label="名称" for="memory-key">
          <SInput id="memory-key" v-model="draft.key" maxlength="200" required />
        </SFormItem>
        <SFormItem label="内容" for="memory-text">
          <STextarea id="memory-text" v-model="draft.text" rows="8" required />
        </SFormItem>
        <SFormItem label="来源" for="memory-source">
          <SInput id="memory-source" v-model="draft.source" />
        </SFormItem>
      </SForm>
      <template #footer>
        <SButton @click="editing = false">取消</SButton>
        <SButton type="submit" form="memory-form" variant="primary" :loading="saving">保存</SButton>
      </template>
    </UiModal>
    <UiModal :open="!!deleting" title="删除记忆" @close="deleting = null">
      <div class="delete-target">
        <UiIcon name="trash" /><strong>{{ deleting?.key }}</strong>
      </div>
      <template #footer>
        <SButton @click="deleting = null">取消</SButton>
        <SButton variant="danger" :loading="saving" @click="remove">删除</SButton>
      </template>
    </UiModal>
  </div>
</template>

<style scoped>
.memory-panel { display: grid; gap: 14px; min-width: 0; }
.memory-panel :deep(.s-card-header) { flex-wrap: wrap; gap: 8px 12px; }
.memory-fields { display: grid; gap: 12px; padding: 16px 20px; }
.memory-fields .form-row { margin: 0; }
.memory-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 16px;
}
.memory-search {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1 1 240px;
  min-width: 0;
}
.memory-search :deep(.s-input) { min-width: 0; }
.table-scroll { overflow-x: auto; }
.memory-panel .pagination { flex-wrap: wrap; gap: 8px; }
@media (max-width: 700px) {
  .memory-fields { padding: 14px 16px; }
  .memory-table, .memory-table tbody { display: block; }
  .memory-table thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
  .memory-table .memory-row {
    display: grid;
    grid-template: 'name actions' 'summary summary' 'updated updated' / minmax(0, 1fr) auto;
    gap: 4px 8px;
    padding: 10px 14px 12px;
    border-top: 1px solid var(--border);
  }
  .memory-table .memory-row td { padding: 0; border: 0; }
  .memory-table .memory-name { grid-area: name; align-self: center; overflow-wrap: anywhere; }
  .memory-table .memory-summary { grid-area: summary; min-width: 0; max-width: none; }
  .memory-table .memory-updated { grid-area: updated; color: var(--muted); font-size: 11px; }
  .memory-table .memory-actions { grid-area: actions; }
}
</style>
