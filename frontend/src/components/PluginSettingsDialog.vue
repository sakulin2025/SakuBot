<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { useConsole } from '../stores/console'
import WorkbenchField from '../plugin-sdk/WorkbenchField.vue'
import PluginManagePanel from './PluginManagePanel.vue'
import PluginDeveloperPanel from './PluginDeveloperPanel.vue'
import type { PluginInfo } from '../types'
type Tab = 'settings' | 'manage' | 'developer'
const props = defineProps<{ plugin: PluginInfo | null; initialTab?: Tab }>()
const emit = defineEmits<{ close: [] }>()
const store = useConsole()
const fields = ref<any[]>([]),
  values = reactive<Record<string, any>>({}),
  configured = ref<Record<string, boolean>>({})
const loading = ref(false),
  saving = ref(false),
  error = ref(''),
  connection = ref(false)
const form = ref<HTMLFormElement>()
const tab = ref<Tab>('manage')
const devScreen = ref<'main' | 'convert'>('main')
const current = computed<PluginInfo | null>(() => {
  const requested = props.plugin
  if (!requested) return null
  return store.plugins.find((item) => item.name === requested.name) || requested
})
const tabs = computed(() => {
  const items: { value: Tab; label: string }[] = []
  const plugin = current.value
  if (plugin?.has_settings) {
    items.push({ value: 'settings', label: (plugin.label || plugin.name) + ' 设置' })
  }
  if (plugin) items.push({ value: 'manage', label: '插件设置' })
  if (plugin?.source) items.push({ value: 'developer', label: '开发者选项' })
  return items
})
const developerPlugin = computed(() =>
  current.value?.source
    ? { name: current.value.name, source: current.value.source }
    : null,
)
let revision = 0
watch(
  () => props.plugin,
  async (plugin) => {
    const current = ++revision
    fields.value = []
    error.value = ''
    Object.keys(values).forEach((k) => delete values[k])
    configured.value = {}
    devScreen.value = 'main'
    if (!plugin) {
      loading.value = false
      return
    }
    const available: Tab[] = ['manage']
    if (plugin.has_settings) available.unshift('settings')
    if (plugin.source) available.push('developer')
    tab.value =
      props.initialTab && available.includes(props.initialTab)
        ? props.initialTab
        : plugin.has_settings
          ? 'settings'
          : 'manage'
    if (!plugin.has_settings) {
      loading.value = false
      return
    }
    loading.value = true
    try {
      const result = await api<any>('plugins/' + plugin.name + '/settings')
      if (current !== revision) return
      fields.value = result.fields
      connection.value = result.requires_connection
      for (const f of result.fields) {
        values[f.key] = result.values[f.key]
        configured.value[f.key] = !!result.values[f.key + '_configured']
      }
    } catch (e) {
      if (current === revision) error.value = e instanceof Error ? e.message : '设置加载失败'
    } finally {
      if (current === revision) loading.value = false
    }
  },
)
async function save() {
  if (!current.value || saving.value || !form.value?.reportValidity()) return
  saving.value = true
  error.value = ''
  try {
    const body = Object.fromEntries(
      fields.value.map((f) => [f.key, f.type === 'number' ? Number(values[f.key]) : values[f.key]]),
    )
    await api('plugins/' + current.value.name + '/settings', { method: 'PUT', body })
    await store.refresh()
    store.toast('设置已保存')
    emit('close')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '设置保存失败'
  } finally {
    saving.value = false
  }
}
</script>
<template>
  <SDialog
    :open="!!plugin"
    :title="(current?.label || '') + '设置'"
    wide
    @close="!saving && emit('close')"
  >
    <STabs v-if="tabs.length > 1" v-model="tab" :items="tabs" variant="segmented" />
    <template v-if="tab === 'settings'">
      <SCard v-if="loading" :loading="true" class="settings-loading" />
      <form v-else ref="form" id="plugin-settings-form" @submit.prevent="save">
        <fieldset class="settings-fields" :disabled="saving">
          <WorkbenchField
            v-for="field in fields"
            :key="field.key"
            v-model="values[field.key]"
            :field="field"
            :options="field.options"
            :configured="configured[field.key]"
          />
        </fieldset>
      </form>
      <div v-if="error" class="settings-error" role="alert">{{ error }}</div>
    </template>
    <template v-else-if="tab === 'manage' && current">
      <PluginManagePanel
        :key="current.name"
        :plugin="current"
        @close="emit('close')"
      />
    </template>
    <template v-else-if="developerPlugin">
      <PluginDeveloperPanel
        v-model:screen="devScreen"
        :key="developerPlugin.name"
        :name="developerPlugin.name"
        :initial="developerPlugin.source"
        @close="emit('close')"
      />
    </template>
    <template #footer>
      <template v-if="tab === 'settings'">
        <SButton :disabled="saving" @click="emit('close')">取消</SButton>
        <SButton
          variant="primary"
          form="plugin-settings-form"
          type="submit"
          :disabled="loading || !fields.length"
          :loading="saving"
        >
          {{ saving && connection ? '正在验证' : connection ? '验证并保存' : '保存设置' }}
        </SButton>
      </template>
      <SButton
        v-else-if="tab === 'developer'"
        @click="devScreen === 'main' ? emit('close') : (devScreen = 'main')"
      >
        {{ devScreen === 'main' ? '关闭' : '取消' }}
      </SButton>
      <SButton v-else @click="emit('close')">关闭</SButton>
    </template>
  </SDialog>
</template>
<style scoped>
.settings-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 0;
  border: 0;
  padding: 4px 0;
  margin: 0;
  min-width: 0;
}
.settings-loading {
  height: 140px;
  border: 0;
  box-shadow: none;
}
.settings-error {
  margin-top: 20px;
  padding: 12px 15px;
  border: 1px solid var(--negative-border);
  border-radius: 10px;
  background: var(--negative-soft);
  color: var(--negative);
  font-size: 13px;
  line-height: 1.7;
}
@media (max-width: 700px) {
  .settings-fields {
    grid-template-columns: 1fr;
  }
}
</style>
