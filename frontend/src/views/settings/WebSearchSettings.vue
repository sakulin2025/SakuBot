<script setup lang="ts">
import { useSystemPanel } from '../system/panel-api'
import { computed, onMounted, reactive, ref } from '../system/panel-ui'
import { useSettingsSave } from './auto-save'

type SearchService = 'tavily' | 'deepseek' | 'searxng'
type DeepSeekAuth = 'key' | 'provider'

interface Config {
  provider: SearchService
  api_key_configured: boolean
  deepseek_api_key_configured: boolean
  deepseek_auth: DeepSeekAuth
  deepseek_provider_id: string
  providers: { id: string; name: string }[]
  legacy_searxng: boolean
}

const panel = useSystemPanel('web')
const { register, saveNow } = useSettingsSave()
const saved = ref<Config>()
const draft = reactive({
  provider: 'tavily' as SearchService,
  api_key: '',
  deepseek_api_key: '',
  deepseek_auth: 'key' as DeepSeekAuth,
  deepseek_provider_id: '',
})
const loading = ref(true)
const error = ref('')

const usingSupplier = computed(() => draft.provider === 'deepseek' && draft.deepseek_auth === 'provider')
const validSupplier = computed(() => saved.value?.providers.some(({ id }) => id === draft.deepseek_provider_id))
const dirty = computed(() => {
  const current = saved.value
  if (!current) return false
  if (draft.provider !== current.provider) return true
  if (draft.provider === 'tavily') return Boolean(draft.api_key.trim())
  if (draft.provider !== 'deepseek') return false
  return draft.deepseek_auth !== current.deepseek_auth || (usingSupplier.value
    ? draft.deepseek_provider_id !== current.deepseek_provider_id
    : Boolean(draft.deepseek_api_key.trim()))
})

function apply(config: Config) {
  draft.provider = config.provider
  draft.deepseek_auth = config.deepseek_auth
  draft.deepseek_provider_id = config.deepseek_provider_id
  draft.api_key = ''
  draft.deepseek_api_key = ''
  saved.value = config
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    apply(await panel.api<Config>('config'))
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '加载失败'
  } finally {
    loading.value = false
  }
}

function changes() {
  if (!dirty.value) return null
  const payload: { provider: SearchService; api_key?: string; deepseek_api_key?: string; deepseek_auth?: DeepSeekAuth; deepseek_provider_id?: string } = {
    provider: draft.provider,
  }
  if (draft.provider === 'tavily') {
    payload.api_key = draft.api_key.trim()
  } else if (draft.provider === 'deepseek') {
    payload.deepseek_auth = draft.deepseek_auth
    if (usingSupplier.value) payload.deepseek_provider_id = draft.deepseek_provider_id
    else payload.deepseek_api_key = draft.deepseek_api_key.trim()
  }
  return payload
}

register(changes, async (payload) => {
  saved.value = await panel.api<Config>('config', payload)
  if (payload.api_key === draft.api_key.trim()) draft.api_key = ''
  if (payload.deepseek_api_key === draft.deepseek_api_key.trim()) draft.deepseek_api_key = ''
}, () => {
  if (draft.provider === 'tavily' && !draft.api_key.trim() && !saved.value?.api_key_configured) return '请填写 Tavily API Key'
  if (usingSupplier.value && !validSupplier.value) return '请选择 DeepSeek 供应商'
  if (draft.provider === 'deepseek' && !usingSupplier.value && !draft.deepseek_api_key.trim() && !saved.value?.deepseek_api_key_configured) return '请填写 DeepSeek API Key'
  return ''
})

onMounted(load)
</script>

<template>
  <SForm id="search-config" class="search-settings" aria-label="网络搜索" :disabled="loading" @submit="saveNow">
    <SSettingsGroup title="网络搜索" :loading="loading">
      <div v-if="saved" class="settings-fields">
        <SFormItem label="搜索服务">
          <SSelect v-model="draft.provider" aria-label="搜索服务">
            <option value="tavily">Tavily</option>
            <option value="deepseek">DeepSeek</option>
            <option v-if="saved.legacy_searxng" value="searxng">SearXNG（已有配置）</option>
          </SSelect>
        </SFormItem>
        <SFormItem v-if="draft.provider === 'tavily'" for="tavily-key">
          <template #label>API Key <span v-if="saved.api_key_configured" class="field-state">已设置</span></template>
          <SInput id="tavily-key" v-model="draft.api_key" type="password" autocomplete="new-password" :required="!saved.api_key_configured" />
        </SFormItem>
        <template v-else-if="draft.provider === 'deepseek'">
          <SFormItem label="认证方式">
            <SSelect v-model="draft.deepseek_auth" aria-label="认证方式">
              <option value="key">API Key</option>
              <option value="provider">使用供应商</option>
            </SSelect>
          </SFormItem>
          <SFormItem v-if="usingSupplier" label="供应商">
            <SSelect v-model="draft.deepseek_provider_id" aria-label="供应商">
              <option value="" disabled>{{ saved.providers.length ? '请选择供应商' : '无可用供应商' }}</option>
              <option v-for="supplier in saved.providers" :key="supplier.id" :value="supplier.id">{{ supplier.name }}</option>
            </SSelect>
          </SFormItem>
          <SFormItem v-else for="deepseek-key">
            <template #label>API Key <span v-if="saved.deepseek_api_key_configured" class="field-state">已设置</span></template>
            <SInput id="deepseek-key" v-model="draft.deepseek_api_key" type="password" autocomplete="new-password" :required="!saved.deepseek_api_key_configured" />
          </SFormItem>
        </template>
      </div>
      <div v-if="error" class="settings-fields">
        <p class="settings-error" role="alert">{{ error }}</p>
        <SButton v-if="!saved" icon="refresh" type="button" @click="load">重新加载</SButton>
      </div>
    </SSettingsGroup>
  </SForm>
</template>

<style scoped>
.search-settings {
  margin-top: 12px;
}
.settings-fields {
  display: grid;
  gap: 18px;
  padding: 20px;
}
.settings-error {
  margin: 0;
  color: var(--negative);
}
</style>
