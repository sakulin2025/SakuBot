<script setup lang="ts">
import { ref, computed, reactive } from 'vue'
import { api, formatDate } from '../api'
import { useConsole } from '../stores/console'
import { sessionToken, unauthorized } from '../credentials'
import UiIcon from '../components/UiIcon.vue'
import UiBadge from '../components/UiBadge.vue'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
import PluginSettingsDialog from '../components/PluginSettingsDialog.vue'
import type { PluginInfo, PluginGitCheck, SystemOperation } from '../types'
const store = useConsole()
const search = ref('')
const builtinsOpen = ref(false)
const matched = computed(() => store.plugins.filter(p =>
  (p.name + p.label).toLowerCase().includes(search.value.toLowerCase())))
const groups = computed(() => [
  { id: 'builtin', label: '内置插件', items: matched.value.filter(p => p.builtin) },
  { id: 'external', label: '第三方扩展', items: matched.value.filter(p => !p.builtin) },
])
const page = (id: string) => store.pages.find((p) => p.plugin_id === id)
const busy = ref(false)
const settingsPlugin = ref<PluginInfo | null>(null)
const importing = ref(false),
  importData = ref(false),
  file = ref<File | null>(null),
  importSession = ref(0)
const exporting = ref<PluginInfo | null>(null),
  exportData = ref(false)
const deleting = ref<PluginInfo | null>(null),
  purge = ref(false)
const gitInstalling = ref(false),
  gitError = ref('')
const gitDraft = reactive({ url: '', ref: '', subdir: '', enable: false })
const gitSourcePlugin = ref<PluginInfo | null>(null),
  gitCheck = ref<PluginGitCheck | null>(null),
  gitCheckError = ref(''),
  gitUpdateError = ref(''),
  gitChecking = ref(false),
  gitUpdating = ref(false)
let gitSession = 0
function fail(error: unknown, fallback: string) {
  store.toast(error instanceof Error ? error.message : fallback, true)
}
function openGitInstall() {
  gitInstalling.value = true
  gitError.value = ''
  Object.assign(gitDraft, { url: '', ref: '', subdir: '', enable: false })
}
async function waitOperation(identifier: string) {
  const deadline = Date.now() + 600000
  while (Date.now() < deadline) {
    const operation = await api<SystemOperation>('system-operations/' + identifier, { timeout: 15000 })
    if (operation.status === 'done') return operation
    if (['failed', 'interrupted', 'cancelled'].includes(operation.status)) {
      throw new Error(operation.error || '操作未完成')
    }
    await new Promise((resolve) => setTimeout(resolve, 800))
  }
  throw new Error('操作仍在执行，请稍后刷新')
}
async function installGit() {
  const url = gitDraft.url.trim()
  if (!url || busy.value) return
  busy.value = true
  gitError.value = ''
  try {
    const receipt = await api<{ operation_id: string }>('plugin-git/install', {
      method: 'POST',
      body: {
        url,
        ref: gitDraft.ref.trim(),
        subdir: gitDraft.subdir.trim(),
        enable: gitDraft.enable,
      },
      timeout: 30000,
    })
    const operation = await waitOperation(receipt.operation_id)
    await store.refresh()
    gitInstalling.value = false
    store.toast(operation.result?.name ? '已安装 ' + operation.result.name : '已安装')
  } catch (error) {
    gitError.value = error instanceof Error ? error.message : '安装失败'
  } finally {
    busy.value = false
  }
}
function openGit(plugin: PluginInfo) {
  gitSession++
  gitSourcePlugin.value = plugin
  gitCheck.value = null
  gitCheckError.value = ''
  gitUpdateError.value = ''
  void checkGit()
}
function closeGit() {
  gitSession++
  gitSourcePlugin.value = null
  gitChecking.value = false
  gitUpdating.value = false
}
async function checkGit() {
  const plugin = gitSourcePlugin.value
  if (!plugin) return
  const session = gitSession
  gitChecking.value = true
  gitCheckError.value = ''
  try {
    const result = await api<PluginGitCheck>('plugins/' + plugin.name + '/git-check', {
      timeout: 45000,
    })
    if (session === gitSession) gitCheck.value = result
  } catch (error) {
    if (session === gitSession) {
      gitCheckError.value = error instanceof Error ? error.message : '检查更新失败'
    }
  } finally {
    if (session === gitSession) gitChecking.value = false
  }
}
async function updateGit() {
  const plugin = gitSourcePlugin.value
  if (!plugin || gitUpdating.value) return
  gitUpdating.value = true
  gitUpdateError.value = ''
  try {
    const receipt = await api<{ operation_id: string }>('plugins/' + plugin.name + '/git-update', {
      method: 'POST',
      body: {},
      timeout: 30000,
    })
    const operation = await waitOperation(receipt.operation_id)
    await store.refresh()
    if (gitSourcePlugin.value?.name === plugin.name) {
      gitSourcePlugin.value = store.plugins.find((item) => item.name === plugin.name) || null
    }
    const message = operation.result?.updated
      ? '已更新到 ' + String(operation.result.commit || '').slice(0, 7)
      : operation.result?.message || '已是最新版本'
    store.toast(
      operation.result?.dependencies_changed ? message + '；依赖声明已变化，建议重启系统' : message,
    )
    if (gitSourcePlugin.value?.name === plugin.name) await checkGit()
  } catch (error) {
    gitUpdateError.value = error instanceof Error ? error.message : '更新失败'
  } finally {
    gitUpdating.value = false
  }
}
function refKindLabel(kind?: string) {
  return kind === 'tag' ? '标签' : kind === 'commit' ? '提交' : '分支'
}
function pageModeLabel(mode?: string) {
  return mode === 'source' ? '源码构建' : mode === 'prebuilt' ? '预构建' : '无'
}
async function toggle(name: string, enabled: boolean) {
  try {
    await store.togglePlugin(name, enabled)
  } catch {}
}
async function reload(name: string) {
  busy.value = true
  try {
    await api('plugins/' + name + '/reload', { method: 'POST' })
    await store.refresh()
    store.toast('已重载')
  } catch (error) {
    fail(error, '重载失败')
  } finally {
    busy.value = false
  }
}
function openExport(plugin: PluginInfo) {
  exporting.value = plugin
  exportData.value = false
}
function openDelete(plugin: PluginInfo) {
  deleting.value = plugin
  purge.value = false
}
function openImport() {
  importing.value = true
  file.value = null
  importData.value = false
  importSession.value++
}
function choose(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0] || null
}
async function transfer(path: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers)
  const token = sessionToken()
  headers.set('Authorization', 'Bearer ' + token)
  const response = await fetch('/api/' + path, { ...init, headers })
  if (response.status === 401) unauthorized(token)
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: '操作失败' }))
    throw new Error(typeof body.detail === 'string' ? body.detail : '操作失败')
  }
  return response
}
async function importPlugin() {
  if (!file.value) return
  busy.value = true
  try {
    await transfer('plugin-packages/import?include_data=' + importData.value, {
      method: 'POST',
      headers: { 'Content-Type': 'application/zip' },
      body: file.value,
    })
    await store.refresh()
    importing.value = false
    store.toast('已导入')
  } catch (error) {
    fail(error, '导入失败')
  } finally {
    busy.value = false
  }
}
async function exportPlugin() {
  if (!exporting.value) return
  busy.value = true
  try {
    const response = await transfer(
      'plugins/' + exporting.value.name + '/export?include_data=' + exportData.value,
    )
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = exporting.value.name + '.zip'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    exporting.value = null
    store.toast('已导出')
  } catch (error) {
    fail(error, '导出失败')
  } finally {
    busy.value = false
  }
}
async function removePlugin() {
  if (!deleting.value) return
  busy.value = true
  try {
    await api('plugins/' + deleting.value.name + '?confirm=true&purge=' + purge.value, { method: 'DELETE' })
    await store.refresh()
    deleting.value = null
    store.toast('已删除')
  } catch (error) {
    fail(error, '删除失败')
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="page-toolbar">
    <div class="search-field">
      <UiIcon name="search" :size="17" />
      <SInput v-model="search" placeholder="搜索插件" aria-label="搜索插件" />
    </div>
    <SButton icon="git" :disabled="busy" @click="openGitInstall">Git 安装</SButton>
    <SButton icon="upload" :disabled="busy" @click="openImport">导入</SButton>
  </div>
  <div v-for="group in groups" :key="group.id" class="plugin-section">
    <button v-if="group.id === 'builtin'" class="plugin-section-toggle" type="button" :aria-expanded="builtinsOpen" @click="builtinsOpen = !builtinsOpen">
      <UiIcon name="right" :size="16" :class="{ expanded: builtinsOpen }" />
      <strong>{{ group.label }}</strong><span class="plugin-section-count">{{ group.items.length }}</span>
    </button>
    <div v-else class="plugin-section-heading"><strong>{{ group.label }}</strong><span class="plugin-section-count">{{ group.items.length }}</span></div>
    <div v-if="group.id !== 'builtin' || builtinsOpen" class="plugin-grid">
    <section v-for="plugin in group.items" :key="plugin.name" class="plugin-card">
      <div class="plugin-card-top">
        <span class="plugin-icon"><UiIcon :name="plugin.icon || 'plugins'" :size="26" /></span>
        <SSwitch
          :model-value="plugin.required || plugin.loaded"
          :disabled="plugin.required || store.saving || busy"
          :label="plugin.label"
          :title="plugin.required ? '基础能力已锁定' : plugin.loaded ? '停用插件' : '启用插件'"
          @change="toggle(plugin.name, $event)"
        />
      </div>
      <div class="plugin-name-row">
        <h2>{{ plugin.label }}</h2>
        <UiBadge v-if="plugin.required" status="enabled" label="基础能力" class="plugin-core-tag" />
        <UiBadge v-else-if="plugin.preinstalled && !plugin.source" status="neutral" label="预装插件" class="plugin-core-tag" />
        <UiBadge v-if="plugin.source" status="accent" label="Git" class="plugin-core-tag" :title="plugin.source.url" />
      </div>
      <span class="plugin-id mono">{{ plugin.name }}</span>
      <div class="plugin-card-bottom">
        <div class="plugin-status"><UiBadge :status="plugin.state" :title="plugin.reason" /></div>
        <div class="plugin-actions">
          <RouterLink
            v-if="page(plugin.name)"
            class="plugin-action"
            :to="page(plugin.name)!.route"
            title="打开页面"
            aria-label="打开页面"
          >
            <UiIcon name="external" :size="16" />
          </RouterLink>
          <SButton
            v-if="plugin.loaded && !plugin.required"
            class="plugin-action"
            icon="refresh"
            :disabled="busy || store.saving"
            title="重载插件"
            aria-label="重载插件"
            @click="reload(plugin.name)"
          />
          <SButton
            v-if="plugin.has_settings"
            class="plugin-action"
            icon="settings"
            :disabled="busy"
            title="插件设置"
            aria-label="插件设置"
            @click="settingsPlugin = plugin"
          />
          <SButton
            v-if="plugin.source"
            class="plugin-action"
            icon="git"
            :disabled="busy"
            title="Git 来源与更新"
            aria-label="Git 来源与更新"
            @click="openGit(plugin)"
          />
          <SButton
            v-if="!plugin.builtin"
            class="plugin-action"
            icon="download"
            :disabled="busy"
            title="导出插件"
            aria-label="导出插件"
            @click="openExport(plugin)"
          />
          <SButton
            v-if="!plugin.builtin"
            class="plugin-action plugin-action-danger"
            icon="trash"
            :disabled="busy"
            title="删除插件"
            aria-label="删除插件"
            @click="openDelete(plugin)"
          />
        </div>
      </div>
    </section>
    </div>
    <UiEmpty v-if="(group.id !== 'builtin' || builtinsOpen) && !group.items.length" label="暂无插件" />
  </div>
  <PluginSettingsDialog :plugin="settingsPlugin" @close="settingsPlugin = null" />
  <UiModal :open="importing" title="导入插件" @close="!busy && (importing = false)">
    <SFormItem label="插件包">
      <SInput
        :key="importSession"
        type="file"
        accept=".zip,application/zip"
        :disabled="busy"
        @change="choose"
      />
    </SFormItem>
    <label class="check-label">
      <SCheckbox v-model="importData" :disabled="busy" />
      导入配置与数据
    </label>
    <template #footer>
      <SButton :disabled="busy" @click="importing = false">取消</SButton>
      <SButton variant="primary" :loading="busy" :disabled="!file" @click="importPlugin">导入</SButton>
    </template>
  </UiModal>
  <UiModal :open="!!exporting" title="导出插件" @close="!busy && (exporting = null)">
    <strong>{{ exporting?.label }}</strong>
    <label class="check-label">
      <SCheckbox v-model="exportData" :disabled="busy" />
      包含配置与数据
    </label>
    <template #footer>
      <SButton :disabled="busy" @click="exporting = null">取消</SButton>
      <SButton variant="primary" :loading="busy" @click="exportPlugin">导出</SButton>
    </template>
  </UiModal>
  <UiModal :open="!!deleting" title="删除插件" @close="!busy && (deleting = null)">
    <strong>{{ deleting?.label }}</strong>
    <span class="cell-sub mono">{{ deleting?.name }}</span>
    <label class="check-label">
      <SCheckbox v-model="purge" :disabled="busy" />
      清除配置与数据
    </label>
    <template #footer>
      <SButton :disabled="busy" @click="deleting = null">取消</SButton>
      <SButton variant="danger" :loading="busy" @click="removePlugin">确认删除</SButton>
    </template>
  </UiModal>
  <UiModal :open="gitInstalling" title="Git 安装" @close="!busy && (gitInstalling = false)">
    <form id="git-install-form" class="git-form" @submit.prevent="installGit">
      <SFormItem label="仓库地址" for="git-url" required>
        <SInput
          id="git-url"
          v-model="gitDraft.url"
          required
          maxlength="2000"
          placeholder="https://example.com/plugin.git"
          :disabled="busy"
        />
      </SFormItem>
      <SFormItem label="分支或标签" for="git-ref">
        <SInput
          id="git-ref"
          v-model="gitDraft.ref"
          maxlength="200"
          placeholder="默认分支"
          :disabled="busy"
        />
      </SFormItem>
      <SFormItem label="子目录" for="git-subdir">
        <SInput
          id="git-subdir"
          v-model="gitDraft.subdir"
          maxlength="300"
          placeholder="可选"
          :disabled="busy"
        />
      </SFormItem>
      <label class="check-label">
        <SCheckbox v-model="gitDraft.enable" :disabled="busy" />
        安装后启用
      </label>
      <p class="git-warning">第三方插件将在 SakuBot 进程中执行代码。</p>
      <p v-if="gitError" class="git-message error" role="alert">{{ gitError }}</p>
    </form>
    <template #footer>
      <SButton :disabled="busy" @click="gitInstalling = false">取消</SButton>
      <SButton
        variant="primary"
        form="git-install-form"
        type="submit"
        :loading="busy"
        :disabled="!gitDraft.url.trim()"
      >
        安装
      </SButton>
    </template>
  </UiModal>
  <UiModal :open="!!gitSourcePlugin" title="Git 来源" @close="!gitUpdating && closeGit()">
    <div v-if="gitSourcePlugin?.source" class="git-details">
      <div class="git-detail-row">
        <span>仓库</span>
        <code>{{ gitSourcePlugin.source.url }}</code>
      </div>
      <div class="git-detail-row">
        <span>分支/标签</span>
        <code>{{ gitSourcePlugin.source.ref }}</code>
        <UiBadge status="neutral" :label="refKindLabel(gitSourcePlugin.source.ref_kind)" />
      </div>
      <div v-if="gitSourcePlugin.source.subdir" class="git-detail-row">
        <span>子目录</span>
        <code>{{ gitSourcePlugin.source.subdir }}</code>
      </div>
      <div class="git-detail-row">
        <span>当前提交</span>
        <code>{{ gitSourcePlugin.source.commit || '旧版安装，版本未确认' }}</code>
      </div>
      <div class="git-detail-row">
        <span>更新时间</span>
        <span>{{ formatDate(gitSourcePlugin.source.updated_at) }}</span>
      </div>
      <div class="git-detail-row">
        <span>页面</span>
        <span>{{ pageModeLabel(gitSourcePlugin.source.page?.mode) }}</span>
      </div>
    </div>
    <div class="git-check-card">
      <div class="git-check-head">
        <strong>更新检查</strong>
        <UiBadge v-if="gitChecking" status="running" label="检查中" />
        <UiBadge v-else-if="gitCheckError" status="error" label="检查失败" />
        <UiBadge v-else-if="gitCheck?.update_available" status="warning" label="可更新" />
        <UiBadge v-else-if="gitCheck" status="done" label="已是最新" />
      </div>
      <p v-if="gitCheckError" class="git-message error" role="alert">{{ gitCheckError }}</p>
      <template v-if="gitCheck">
        <div v-if="gitCheck.update_available" class="git-detail-row">
          <span>远程提交</span>
          <code>{{ gitCheck.remote_commit }}</code>
        </div>
        <p v-if="gitCheck.page_rebuild_required || gitCheck.sdk_changed" class="git-warning">
          SDK {{ gitCheck.sdk_version || '—' }} → {{ gitCheck.current_sdk_version || '—' }}，页面需重新构建
        </p>
        <p v-if="gitCheck.local_modified" class="git-warning">本地程序文件已修改，更新会覆盖本地修改。</p>
      </template>
    </div>
    <p v-if="gitUpdateError" class="git-message error" role="alert">{{ gitUpdateError }}</p>
    <template #footer>
      <SButton :disabled="gitUpdating" @click="closeGit()">关闭</SButton>
      <SButton :loading="gitChecking" :disabled="gitChecking || gitUpdating" @click="checkGit">
        检查更新
      </SButton>
      <SButton
        variant="primary"
        :loading="gitUpdating"
        :disabled="
          gitChecking ||
          gitUpdating ||
          (gitCheck
            ? !gitCheck.update_available && !gitCheck.sdk_changed && !gitCheck.local_modified
            : true)
        "
        @click="updateGit"
      >
        拉取更新
      </SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.plugin-section { margin-top: 22px; }
.plugin-section-toggle, .plugin-section-heading { display:flex;align-items:center;gap:10px;width:100%;padding:14px 16px;margin:0 0 14px;border:1px solid var(--border);border-radius:12px;background:var(--surface);color:var(--ink);text-align:left;font:inherit; }
.plugin-section-toggle { cursor:pointer; transition:border-color .18s, background .18s; }
.plugin-section-toggle:hover { border-color:var(--accent-border);background:var(--accent-soft); }
.plugin-section-toggle svg { color:var(--accent);transition:transform .2s ease; }
.plugin-section-toggle svg.expanded { transform:rotate(90deg); }
.plugin-section-heading { border:0;background:transparent;padding:8px 0; }
.plugin-section-count { margin-left:auto;color:var(--muted);font-size:12px; }

.plugin-name-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 28px;
  flex-wrap: wrap;
}
.plugin-name-row h2 {
  margin: 0;
  font-size: 15px;
  line-height: 1.6;
}
.plugin-core-tag {
  font-size: 10px;
  white-space: nowrap;
  flex-shrink: 0;
}
.plugin-card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: nowrap;
}
.plugin-status {
  display: flex;
  align-items: center;
  flex-shrink: 0;
}
.plugin-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
  flex-wrap: wrap;
  margin-left: auto;
}
.plugin-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  min-height: 30px;
  padding: 0;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  color: var(--muted);
  box-shadow: 0 1px 2px var(--shadow-color);
  transition:
    background var(--s-motion),
    border-color var(--s-motion),
    color var(--s-motion),
    transform var(--s-motion);
}
.plugin-action:hover:not(:disabled) {
  color: var(--accent);
  border-color: var(--accent-border);
  background: var(--accent-soft);
  transform: translateY(-1px);
}
.plugin-action:focus-visible {
  outline: 0;
  box-shadow: var(--s-ring);
}
.plugin-action-danger:hover:not(:disabled) {
  color: var(--negative);
  border-color: var(--negative-border);
  background: var(--negative-soft);
}
.plugin-action:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}
.git-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.git-details, .git-check-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.git-check-card {
  margin-top: 18px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
}
.git-check-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.git-detail-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  font-size: 12px;
  color: var(--muted);
}
.git-detail-row > span:first-child {
  flex: 0 0 72px;
}
.git-detail-row code {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--ink);
  font-size: 12px;
}
.git-warning {
  margin: 0;
  color: var(--warning);
  font-size: 11px;
  line-height: 1.6;
}
.git-message {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
}
.git-message.error {
  color: var(--negative);
}
@media (max-width: 420px) {
  .plugin-actions {
    gap: 4px;
  }
  .plugin-action {
    width: 28px;
    height: 28px;
    min-height: 28px;
  }
}
</style>
