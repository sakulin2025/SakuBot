<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api } from '../../api'
import { useConsole } from '../../stores/console'
import { waitOperation } from '../../systemOperations'

interface MissingPlugin {
  id: string
  label: string
  installable: boolean
}

const store = useConsole()
const controller = new AbortController()
const { signal } = controller
const items = ref<MissingPlugin[]>([])
const loading = ref(true)
const error = ref('')
const installing = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    items.value = await api<MissingPlugin[]>('preinstalled-plugins/missing', { signal })
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function reinstall(item: MissingPlugin) {
  if (!item.installable || installing.value) return
  installing.value = item.id
  try {
    const receipt = await api<{ operation_id: string }>('system-operations', {
      body: { action: 'plugin.reinstall', payload: { id: item.id } }, signal,
    })
    await waitOperation(receipt.operation_id, signal)
    if (signal.aborted) return
    items.value = items.value.filter(row => row.id !== item.id)
    store.toast('已重新安装 ' + item.label)
    await store.refresh()
  } catch (exc) {
    if (signal.aborted) return
    store.toast(exc instanceof Error ? exc.message : '重新安装失败', true)
    await load()
  } finally {
    installing.value = ''
  }
}

onMounted(load)
onUnmounted(() => controller.abort())
</script>

<template>
  <SCard title="重新安装已删除的预装插件">
    <div class="form-body" aria-live="polite">
      <span v-if="loading" class="field-state">加载中…</span>
      <div v-else-if="error" class="settings-row">
        <span role="alert">{{ error }}</span>
        <SButton type="button" @click="load">重试</SButton>
      </div>
      <span v-else-if="!items.length" class="field-state">暂无已删除的预装插件</span>
      <template v-else>
        <div v-for="item in items" :key="item.id" class="settings-row">
          <div class="identity">
            <strong>{{ item.label }}</strong>
            <small v-if="item.label !== item.id" class="field-state mono">{{ item.id }}</small>
          </div>
          <SButton v-if="item.installable" type="button" :disabled="!!installing"
            :loading="installing === item.id" :aria-label="'重新安装 ' + item.label" @click="reinstall(item)">
            {{ installing === item.id ? '安装中' : '重新安装' }}
          </SButton>
          <span v-else class="field-state">无法安装</span>
        </div>
      </template>
    </div>
  </SCard>
</template>

<style scoped>
.identity { display: grid; gap: 3px; min-width: 0; overflow-wrap: anywhere; }
.settings-row > :last-child { flex-shrink: 0; }
</style>
