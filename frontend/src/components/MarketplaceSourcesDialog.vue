<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import type { MarketplaceSettings, MarketplaceSource } from '../types'
import UiModal from './UiModal.vue'
import UiBadge from './UiBadge.vue'
import SecretInput from './SecretInput.vue'

interface EditableSource {
  id: string
  name: string
  kind: 'github' | 'url'
  repository: string
  branch: string
  path: string
  url: string
  submit_pr_url: string
  enabled: boolean
  builtin: boolean
  local_market?: boolean
  status?: MarketplaceSource['status']
  error?: string
}

const props = defineProps<{
  open: boolean
  sources: MarketplaceSource[]
  settings: MarketplaceSettings
  defaultRepository: string
  saving: boolean
}>()

const emit = defineEmits<{
  close: []
  save: [payload: Record<string, unknown>]
}>()

const list = ref<EditableSource[]>([])
const rawMirror = ref('')
const gitMirror = ref('')
const githubToken = ref('')
const clearToken = ref(false)
const formError = ref('')

const editingIndex = ref<number | null>(null)
const creating = ref(false)
const draft = reactive<EditableSource>({
  id: '',
  name: '',
  kind: 'github',
  repository: '',
  branch: 'main',
  path: 'index.json',
  url: '',
  submit_pr_url: '',
  enabled: true,
  builtin: false,
})

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return
    list.value = props.sources.map((item) => ({
      id: item.id,
      name: item.name,
      kind: item.kind,
      repository: item.repository,
      branch: item.branch || 'main',
      path: item.path || 'index.json',
      url: item.url,
      submit_pr_url: item.kind === 'url' ? item.submit_pr_url : '',
      enabled: item.enabled,
      builtin: item.builtin,
      status: item.status,
      local_market: item.local_market,
      error: item.error,
    }))
    rawMirror.value = props.settings.raw_mirror
    gitMirror.value = props.settings.git_mirror
    githubToken.value = ''
    clearToken.value = false
    editingIndex.value = null
    creating.value = false
    formError.value = ''
  },
)

function statusBadge(source: EditableSource) {
  if (!source.enabled) return { status: 'disabled', label: '未启用' }
  if (source.status === 'ok') return { status: 'done', label: '正常' }
  if (source.status === 'stale') return { status: 'warning', label: '缓存' }
  if (source.status === 'error') return { status: 'error', label: '失败' }
  return { status: 'neutral', label: '待刷新' }
}

function startAdd() {
  creating.value = true
  editingIndex.value = null
  formError.value = ''
  Object.assign(draft, {
    id: '',
    name: '',
    kind: 'github' as const,
    repository: '',
    branch: 'main',
    path: 'index.json',
    url: '',
    submit_pr_url: '',
    enabled: true,
    builtin: false,
  })
}

function startEdit(index: number) {
  const item = list.value[index]
  if (!item) return
  creating.value = false
  editingIndex.value = index
  formError.value = ''
  Object.assign(draft, { ...item })
}

function cancelEdit() {
  creating.value = false
  editingIndex.value = null
  formError.value = ''
}

function applySourceEdit() {
  formError.value = ''
  const id = draft.id.trim()
  const name = draft.name.trim()
  if (!/^[a-z][a-z0-9_-]{0,39}$/.test(id)) {
    formError.value = '市场源 ID 须以小写字母开头，仅含小写字母、数字、下划线或短横线'
    return
  }
  if (!name || name.length > 60) {
    formError.value = '市场源名称须为 1～60 字'
    return
  }
  const duplicate = list.value.findIndex((item, idx) => item.id === id && idx !== editingIndex.value)
  if (duplicate !== -1) {
    formError.value = '市场源 ID 重复'
    return
  }
  if (draft.kind === 'github') {
    if (!/^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(draft.repository.trim())) {
      formError.value = 'GitHub 仓库须为 owner/repo 格式'
      return
    }
  } else if (!/^https?:\/\/\S+$/i.test(draft.url.trim())) {
    formError.value = '索引地址须为 http(s):// 链接'
    return
  }

  const next: EditableSource = {
    id,
    name,
    kind: draft.kind,
    repository: draft.kind === 'github' ? draft.repository.trim() : '',
    branch: draft.kind === 'github' ? draft.branch.trim() || 'main' : '',
    path: draft.kind === 'github' ? draft.path.trim() || 'index.json' : '',
    url: draft.kind === 'url' ? draft.url.trim() : '',
    submit_pr_url: draft.submit_pr_url.trim(),
    enabled: draft.enabled,
    builtin: draft.builtin,
  }
  if (editingIndex.value !== null) {
    list.value.splice(editingIndex.value, 1, next)
  } else {
    list.value.push(next)
  }
  cancelEdit()
}

function removeSource(index: number) {
  if (list.value[index]?.builtin) return
  list.value.splice(index, 1)
  if (editingIndex.value === index) cancelEdit()
}

function resetOfficial(index: number) {
  const current = list.value[index]
  if (!current?.builtin) return
  list.value.splice(index, 1, {
    id: 'official',
    name: 'SakuBot 插件市场',
    kind: 'github',
    repository: props.defaultRepository,
    branch: 'main',
    path: 'index.json',
    url: '',
    submit_pr_url: '',
    enabled: true,
    builtin: true,
  })
}

function submitAll() {
  if (creating.value || editingIndex.value !== null) {
    applySourceEdit()
    if (formError.value) return
  }
  emit('save', {
    sources: list.value.map((item) => ({
      id: item.id,
      name: item.name,
      kind: item.kind,
      repository: item.repository,
      branch: item.branch,
      path: item.path,
      url: item.url,
      submit_pr_url: item.submit_pr_url,
      enabled: item.enabled,
      builtin: item.builtin,
    })),
    raw_mirror: rawMirror.value.trim(),
    git_mirror: gitMirror.value.trim(),
    github_token: clearToken.value ? '' : githubToken.value.trim(),
    clear_github_token: clearToken.value,
  })
}
</script>

<template>
  <UiModal :open="open" title="市场源与网络配置" wide @close="!saving && emit('close')">
    <div class="mkt-sources-section">
      <div class="mkt-section-head">
        <strong>市场源</strong>
        <SButton
          v-if="!creating && editingIndex === null"
          size="small"
          icon="plus"
          :disabled="saving"
          @click="startAdd"
        >
          新增市场源
        </SButton>
      </div>

      <div class="mkt-source-list">
        <div v-for="(item, index) in list" :key="item.id" class="mkt-source-row">
          <div class="mkt-source-main">
            <div class="mkt-source-title">
              <strong>{{ item.name }}{{ item.local_market ? '（本地）' : '' }}</strong>
              <UiBadge v-if="item.builtin" status="neutral" label="默认" :dot="false" />
              <UiBadge :status="statusBadge(item).status" :label="statusBadge(item).label" />
            </div>
            <span class="mono mkt-source-meta">
              {{ item.kind === 'github' ? `${item.repository}@${item.branch}/${item.path}` : item.url }}
            </span>
          </div>
          <div class="mkt-source-actions">
            <SSwitch v-model="item.enabled" :disabled="saving" :label="'启用 ' + item.name" />
            <SButton
              class="plugin-action"
              icon="edit"
              :disabled="saving"
              title="编辑市场源"
              aria-label="编辑市场源"
              @click="startEdit(index)"
            />
            <SButton
              v-if="item.builtin"
              class="plugin-action"
              icon="refresh"
              :disabled="saving"
              title="恢复默认源"
              aria-label="恢复默认源"
              @click="resetOfficial(index)"
            />
            <SButton
              v-else
              class="plugin-action plugin-action-danger"
              icon="trash"
              :disabled="saving"
              title="删除市场源"
              aria-label="删除市场源"
              @click="removeSource(index)"
            />
          </div>
        </div>
      </div>

      <div v-if="creating || editingIndex !== null" class="mkt-editor">
        <p v-if="creating || !draft.builtin" role="note">仅添加可信市场。安装并启用的插件可执行代码，访问本机数据和凭据。</p>
        <div class="mkt-editor-grid">
          <SFormItem label="源 ID" for="mkt-src-id" required>
            <SInput
              id="mkt-src-id"
              v-model="draft.id"
              :disabled="saving || draft.builtin"
              placeholder="community"
              maxlength="40"
            />
          </SFormItem>
          <SFormItem label="名称" for="mkt-src-name" required>
            <SInput id="mkt-src-name" v-model="draft.name" :disabled="saving" placeholder="社区市场" maxlength="60" />
          </SFormItem>
        </div>

        <SFormItem label="类型" for="mkt-src-kind" required>
          <SSelect id="mkt-src-kind" v-model="draft.kind" :disabled="saving">
            <option value="github">GitHub 仓库</option>
            <option value="url">自定义索引 URL</option>
          </SSelect>
        </SFormItem>

        <template v-if="draft.kind === 'github'">
          <SFormItem label="GitHub 仓库" for="mkt-src-repo" required>
            <SInput
              id="mkt-src-repo"
              v-model="draft.repository"
              :disabled="saving"
              placeholder="owner/sakubot-marketplace"
              maxlength="200"
            />
          </SFormItem>
          <div class="mkt-editor-grid">
            <SFormItem label="分支" for="mkt-src-branch">
              <SInput id="mkt-src-branch" v-model="draft.branch" :disabled="saving" placeholder="main" maxlength="200" />
            </SFormItem>
            <SFormItem label="索引路径" for="mkt-src-path">
              <SInput
                id="mkt-src-path"
                v-model="draft.path"
                :disabled="saving"
                placeholder="index.json"
                maxlength="200"
              />
            </SFormItem>
          </div>
        </template>

        <template v-else>
          <SFormItem label="索引地址" for="mkt-src-url" required>
            <SInput
              id="mkt-src-url"
              v-model="draft.url"
              :disabled="saving"
              placeholder="https://example.com/index.json"
              maxlength="2000"
            />
          </SFormItem>
          <SFormItem label="提交 PR 链接" for="mkt-src-pr">
            <SInput
              id="mkt-src-pr"
              v-model="draft.submit_pr_url"
              :disabled="saving"
              placeholder="可选"
              maxlength="500"
            />
          </SFormItem>
        </template>

        <p v-if="formError" class="mkt-error" role="alert">{{ formError }}</p>

        <div class="mkt-editor-actions">
          <SButton size="small" :disabled="saving" @click="cancelEdit">取消编辑</SButton>
          <SButton size="small" variant="primary" :disabled="saving" @click="applySourceEdit">应用到列表</SButton>
        </div>
      </div>

      <div class="mkt-network">
        <strong>镜像与凭据</strong>
        <SFormItem label="Raw 索引镜像" for="mkt-raw-mirror">
          <SInput
            id="mkt-raw-mirror"
            v-model="rawMirror"
            :disabled="saving"
            placeholder="https://gh-proxy.com/ 或 https://cdn.jsdelivr.net/gh/{owner}/{repo}@{branch}/{path}"
            maxlength="500"
          />
        </SFormItem>
        <SFormItem label="安装包下载镜像" for="mkt-git-mirror">
          <SInput
            id="mkt-git-mirror"
            v-model="gitMirror"
            :disabled="saving"
            placeholder="https://gh-proxy.com/"
            maxlength="500"
          />
        </SFormItem>
        <SFormItem label="GitHub Token" for="mkt-gh-token">
          <SecretInput
            id="mkt-gh-token"
            v-model="githubToken"
            :disabled="saving || clearToken"
            :placeholder="settings.github_token_configured ? '已配置，留空保持不变' : '可选'"
            maxlength="500"
          />
        </SFormItem>
        <label v-if="settings.github_token_configured" class="check-label">
          <SCheckbox v-model="clearToken" :disabled="saving" />
          清除已保存的 GitHub Token
        </label>
      </div>
    </div>

    <template #footer>
      <SButton :disabled="saving" @click="emit('close')">取消</SButton>
      <SButton variant="primary" :loading="saving" @click="submitAll">保存</SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.mkt-sources-section {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.mkt-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.mkt-source-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mkt-source-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
}
.mkt-source-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.mkt-source-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}
.mkt-source-meta {
  font-size: 11px;
  color: var(--muted);
  overflow-wrap: anywhere;
}
.mkt-source-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.mkt-editor {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px;
  border: 1px solid var(--accent-border);
  border-radius: 10px;
  background: var(--surface);
}
.mkt-editor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.mkt-editor-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.mkt-network {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.mkt-error {
  margin: 0;
  font-size: 12px;
  color: var(--negative);
}
@media (max-width: 640px) {
  .mkt-editor-grid {
    grid-template-columns: 1fr;
  }
  .mkt-source-row {
    flex-direction: column;
    align-items: stretch;
  }
  .mkt-source-actions {
    justify-content: flex-end;
  }
}
</style>
