<script setup lang="ts">
import { computed, onMounted, reactive, ref, usePluginHost } from '@sakubot/ui'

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

const host = usePluginHost()
const saved = ref<Config>()
const draft = reactive({
  provider: 'tavily' as SearchService,
  api_key: '',
  deepseek_api_key: '',
  deepseek_auth: 'key' as DeepSeekAuth,
  deepseek_provider_id: '',
})
const loading = ref(true)
const saving = ref(false)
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
    apply(await host.api<Config>('config'))
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!dirty.value || saving.value || (usingSupplier.value && !validSupplier.value)) return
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
  saving.value = true
  error.value = ''
  try {
    apply(await host.api<Config>('config', payload))
    host.toast('已保存')
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : '保存失败'
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <main class="search-settings">
    <SForm id="search-config" :disabled="loading || saving" @submit="save">
      <SCard title="搜索设置" :loading="loading">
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
      </SCard>
    </SForm>
    <SPageHeader v-if="saved" title="搜索设置" floating>
      <SButton
        type="submit"
        form="search-config"
        icon="check"
        :variant="dirty ? 'primary' : 'default'"
        :disabled="!dirty || (usingSupplier && !validSupplier)"
        :loading="saving"
      >保存配置</SButton>
    </SPageHeader>
  </main>
</template>

<style scoped>
.search-settings {
  max-width: 820px;
  margin: 0 auto;
  padding-bottom: 90px;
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
