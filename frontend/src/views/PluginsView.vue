<script setup lang="ts">
import { ref, computed } from 'vue'
import { api } from '../api'
import { useConsole } from '../stores/console'
import { sessionToken, unauthorized } from '../credentials'
import UiIcon from '../components/UiIcon.vue'
import PluginIcon from '../components/PluginIcon.vue'
import UiBadge from '../components/UiBadge.vue'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
import PluginSettingsDialog from '../components/PluginSettingsDialog.vue'
import type { PluginInfo } from '../types'
const store = useConsole()
const search = ref('')
const matched = computed(() => store.plugins.filter(p =>
  (p.name + p.label).toLowerCase().includes(search.value.toLowerCase())))
const page = (id: string) => store.pages.find((p) => p.plugin_id === id)
const busy = ref(false)
const updating = ref('')
const settingsPlugin = ref<PluginInfo | null>(null)
const importing = ref(false),
  importData = ref(false),
  file = ref<File | null>(null),
  importSession = ref(0)
function fail(error: unknown, fallback: string) {
  store.toast(error instanceof Error ? error.message : fallback, true)
}
function stateLabel(state?: string) {
  return state === 'enabled'
    ? '已启用'
    : state === 'pending_configuration'
      ? '待配置'
      : state === 'unavailable'
        ? '不可用'
        : '未启用'
}
async function toggle(name: string, enabled: boolean) {
  try {
    await store.togglePlugin(name, enabled)
  } catch {}
}
async function updatePlugin(plugin: PluginInfo) {
  if (busy.value || updating.value) return
  updating.value = plugin.name
  try {
    const result = await api<{ operation_id?: string }>(
      'plugins/' + encodeURIComponent(plugin.name) + '/development/marketplace_update',
      { method: 'POST', body: {} },
    )
    if (result?.operation_id) {
      store.toast('已加入系统任务')
    } else {
      await store.refresh()
      store.toast('已更新市场发行包')
    }
  } catch (error) {
    fail(error, '更新失败')
  } finally {
    updating.value = ''
  }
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
</script>
<template>
  <div class="page-toolbar">
    <div class="search-field">
      <UiIcon name="search" :size="17" />
      <SInput v-model="search" placeholder="搜索插件" aria-label="搜索插件" />
    </div>
  </div>
  <Teleport to="body"><div class="floating-actions">
    <SButton
      icon="refresh"
      :loading="store.checkingUpdates"
      :disabled="busy || store.checkingUpdates"
      @click="store.checkUpdates()"
    >
      检查更新
    </SButton>
    <SButton icon="upload" :disabled="busy" @click="openImport">导入</SButton>
  </div></Teleport>
  <div class="plugin-section">
    <div class="plugin-grid">
    <section v-for="plugin in matched" :key="plugin.name" class="plugin-card">
      <div class="plugin-card-info">
        <div class="plugin-card-top">
          <PluginIcon :plugin="plugin" />
          <SSwitch
            :model-value="plugin.required || plugin.loaded"
            :disabled="plugin.required || store.saving || busy"
            :label="plugin.label"
            :title="plugin.required ? '基础能力已锁定' : plugin.loaded ? '停用插件' : '启用插件'"
            @change="toggle(plugin.name, $event)"
          />
        </div>
        <div class="plugin-name-row">
          <span
            class="plugin-state-dot"
            :class="plugin.state"
            :title="plugin.reason || stateLabel(plugin.state)"
            :aria-label="stateLabel(plugin.state)"
          ></span>
          <h2>{{ plugin.label }}</h2>
          <UiBadge v-if="plugin.required" status="enabled" label="基础能力" class="plugin-core-tag" />
          <UiBadge v-else-if="plugin.builtin" status="neutral" label="内置" :dot="false" class="plugin-core-tag" />
          <UiBadge v-else-if="plugin.source?.development" status="warning" label="开发中" :dot="false" class="plugin-core-tag" />
          <UiBadge v-else-if="plugin.source?.marketplace" status="neutral" label="市场" :dot="false" class="plugin-core-tag" />
          <UiBadge v-else-if="plugin.preinstalled" status="neutral" label="预装" :dot="false" class="plugin-core-tag" />
        </div>
        <span class="plugin-id mono">{{ plugin.name }}</span>
        <p v-if="plugin.description" class="plugin-description">{{ plugin.description }}</p>
      </div>
      <div class="plugin-card-bottom">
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
            v-if="plugin.update_available && plugin.update"
            class="plugin-action plugin-action-update"
            icon="refresh"
            :loading="updating === plugin.name"
            :disabled="busy || !!updating"
            :title="'更新到 v' + plugin.update.version + (plugin.update.revision ? ' r' + plugin.update.revision : '')"
            :aria-label="'更新插件到 v' + plugin.update.version"
            @click="updatePlugin(plugin)"
          />
          <SButton
            v-if="plugin.has_settings || plugin.source"
            class="plugin-action"
            icon="gear"
            :disabled="busy"
            title="设置"
            aria-label="设置"
            @click="settingsPlugin = plugin"
          />
        </div>
      </div>
    </section>
    </div>
    <UiEmpty v-if="!matched.length" label="暂无插件" />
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
    <SFormItem label="导入配置与数据"><SCheckbox aria-label="导入配置与数据" v-model="importData" :disabled="busy" /></SFormItem>
    <template #footer>
      <SButton :disabled="busy" @click="importing = false">取消</SButton>
      <SButton variant="primary" :loading="busy" :disabled="!file" @click="importPlugin">导入</SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.plugin-section { margin-top: 22px; }
.plugin-card {
  display: flex;
  flex-direction: column;
}
.plugin-card-info {
  flex: 1;
  padding-bottom: 25px;
}
.plugin-card .plugin-card-bottom {
  margin-top: 0;
}
@media (max-width: 700px) {
  .plugin-card-info {
    padding-bottom: 22px;
  }
}
</style>
