<script setup lang="ts">
import { computed, ref } from 'vue'
import UiBadge from './UiBadge.vue'
import UiModal from './UiModal.vue'
import { api } from '../api'
import { sessionToken, unauthorized } from '../credentials'
import { useConsole } from '../stores/console'
import type { PluginInfo } from '../types'
const props = defineProps<{ plugin: PluginInfo }>()
const emit = defineEmits<{ close: [] }>()
const store = useConsole()
const busy = ref(false)
const pending = ref('')
const exportOpen = ref(false)
const exportData = ref(false)
const exporting = ref(false)
const deleteOpen = ref(false)
const purge = ref(false)
const deleting = ref(false)
const market = computed(() => props.plugin.source?.marketplace || null)
function stateLabel(state?: string) {
  return state === 'enabled'
    ? '已启用'
    : state === 'pending_configuration'
      ? '待配置'
      : state === 'unavailable'
        ? '不可用'
        : '未启用'
}
function fail(error: unknown, fallback: string) {
  store.toast(error instanceof Error ? error.message : fallback, true)
}
async function toggle(enabled: boolean) {
  if (busy.value || store.saving) return
  pending.value = 'toggle'
  busy.value = true
  try {
    await store.togglePlugin(props.plugin.name, enabled)
  } catch {
  } finally {
    busy.value = false
    pending.value = ''
  }
}
async function reload() {
  if (busy.value) return
  busy.value = true
  pending.value = 'reload'
  try {
    await api('plugins/' + encodeURIComponent(props.plugin.name) + '/reload', { method: 'POST' })
    await store.refresh()
    store.toast('已重载')
  } catch (error) {
    fail(error, '重载失败')
  } finally {
    busy.value = false
    pending.value = ''
  }
}
async function updateMarket() {
  if (busy.value) return
  busy.value = true
  pending.value = 'marketplace_update'
  try {
    const result = await api<{ operation_id?: string }>(
      'plugins/' + encodeURIComponent(props.plugin.name) + '/development/marketplace_update',
      { method: 'POST', body: {} },
    )
    if (result?.operation_id) {
      store.toast('已加入系统任务')
      emit('close')
      return
    }
    await store.refresh()
    store.toast('已更新市场发行包')
  } catch (error) {
    fail(error, '更新失败')
  } finally {
    busy.value = false
    pending.value = ''
  }
}
function openExport() {
  exportData.value = false
  exportOpen.value = true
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
async function exportPlugin() {
  if (exporting.value) return
  exporting.value = true
  try {
    const response = await transfer(
      'plugins/' +
        encodeURIComponent(props.plugin.name) +
        '/export?include_data=' +
        exportData.value,
    )
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = props.plugin.name + '.zip'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    exportOpen.value = false
    store.toast('已导出')
  } catch (error) {
    fail(error, '导出失败')
  } finally {
    exporting.value = false
  }
}
function openDelete() {
  purge.value = false
  deleteOpen.value = true
}
async function removePlugin() {
  if (deleting.value) return
  deleting.value = true
  try {
    await api(
      'plugins/' +
        encodeURIComponent(props.plugin.name) +
        '?confirm=true&purge=' +
        purge.value,
      { method: 'DELETE' },
    )
    await store.refresh()
    deleteOpen.value = false
    store.toast('已删除')
    emit('close')
  } catch (error) {
    fail(error, '删除失败')
  } finally {
    deleting.value = false
  }
}
</script>
<template>
  <div class="content">
    <div class="plugin-status">
      <div class="status-line">
        <UiBadge :status="plugin.state" :label="stateLabel(plugin.state)" />
        <UiBadge v-if="plugin.required" status="enabled" label="基础能力" :dot="false" />
        <UiBadge v-else-if="plugin.builtin" status="neutral" label="内置" :dot="false" />
        <UiBadge
          v-else-if="plugin.source?.development"
          status="warning"
          label="开发中"
          :dot="false"
        />
        <UiBadge
          v-else-if="plugin.source?.marketplace"
          status="neutral"
          label="市场"
          :dot="false"
        />
        <UiBadge
          v-else-if="plugin.preinstalled"
          status="neutral"
          label="预装"
          :dot="false"
        />
        <span v-if="plugin.version" class="plugin-meta">v{{ plugin.version }}</span>
      </div>
      <span class="plugin-id mono">{{ plugin.name }}</span>
      <span v-if="market" class="plugin-meta">
        {{ market.source_name }} · {{ market.version }} r{{ market.revision || 0 }}
      </span>
      <span v-if="plugin.reason" class="plugin-reason">{{ plugin.reason }}</span>
    </div>
    <div class="settings-fields">
      <SFormItem label="启用插件">
        <SSwitch
          :model-value="plugin.required || plugin.loaded"
          :disabled="plugin.required || store.saving || busy"
          :loading="pending === 'toggle'"
          :label="plugin.label"
          :title="plugin.required ? '基础能力已锁定' : plugin.loaded ? '停用插件' : '启用插件'"
          @change="toggle"
        />
      </SFormItem>
      <SFormItem label="重载插件">
        <SButton
          :loading="pending === 'reload'"
          :disabled="busy || store.saving || plugin.required || !plugin.loaded"
          @click="reload"
        >
          重载
        </SButton>
      </SFormItem>
      <SFormItem
        v-if="market && !plugin.source?.development"
        label="更新市场发行包"
      >
        <SButton
          :loading="pending === 'marketplace_update'"
          :disabled="busy"
          @click="updateMarket"
        >
          更新
        </SButton>
      </SFormItem>
      <SFormItem
        v-if="!plugin.builtin"
        label="导出插件"
        description="可以同时把插件的配置和数据导出"
      >
        <SButton :disabled="busy || exporting" @click="openExport">导出</SButton>
      </SFormItem>
      <SFormItem v-if="!plugin.builtin" label="删除插件">
        <SButton
          variant="danger"
          :disabled="busy || deleting"
          @click="openDelete"
        >
          删除
        </SButton>
      </SFormItem>
    </div>
    <UiModal :open="exportOpen" title="导出插件" @close="!exporting && (exportOpen = false)">
      <strong>{{ plugin.label }}</strong>
      <SFormItem label="包含配置与数据">
        <SCheckbox aria-label="包含配置与数据" v-model="exportData" :disabled="exporting" />
      </SFormItem>
      <template #footer>
        <SButton :disabled="exporting" @click="exportOpen = false">取消</SButton>
        <SButton variant="primary" :loading="exporting" @click="exportPlugin">导出</SButton>
      </template>
    </UiModal>
    <UiModal :open="deleteOpen" title="删除插件" @close="!deleting && (deleteOpen = false)">
      <strong>{{ plugin.label }}</strong>
      <span class="cell-sub mono">{{ plugin.name }}</span>
      <SFormItem label="清除配置与数据">
        <SCheckbox aria-label="清除配置与数据" v-model="purge" :disabled="deleting" />
      </SFormItem>
      <template #footer>
        <SButton :disabled="deleting" @click="deleteOpen = false">取消</SButton>
        <SButton variant="danger" :loading="deleting" @click="removePlugin">确认删除</SButton>
      </template>
    </UiModal>
  </div>
</template>
<style scoped>
.content {
  display: grid;
  gap: 12px;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  overflow-wrap: anywhere;
}
.plugin-status {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
  min-width: 0;
}
.status-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.plugin-meta {
  color: var(--muted);
  font-size: 12px;
}
.plugin-reason {
  color: var(--muted);
  font-size: 11px;
  line-height: 1.5;
  flex-basis: 100%;
}
.settings-fields {
  display: grid;
  gap: 0;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  padding: 4px 0;
}
</style>
