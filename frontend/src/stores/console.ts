import { computed, ref, watch } from 'vue'
import { setSystemZone } from '../timezone'
import { defineStore } from 'pinia'
import { request as callApi } from '../client'
import { api, ApiError } from '../api'
import type {
  Configuration,
  Setup,
  Status,
  PluginRegistry,
  PluginPage,
  PluginInfo,
  Persona,
  AgentCatalog,
  AgentInfo,
  ArrangementFrequency,
  UpdateCheckResult,
} from '../types'
import { synchronizePluginRoutes } from '../plugin-routes'
import { clearToken, rememberToken, setSessionToken } from '../credentials'
import type { Catalog as ArrangementCatalog } from '../views/system/arrangements/types'

export const useConsole = defineStore('console', () => {
  const authenticated = ref(false)
  const status = ref<Status | null>(null)
  const config = ref<Configuration | null>(null)
  watch(() => config.value?.timezone, setSystemZone, { flush: 'sync' })
  const setup = ref<Setup | null>(null)
  const pages = ref<PluginPage[]>([])
  const plugins = ref<PluginInfo[]>([])
  const personas = ref<Persona[]>([])
  const agents = ref<AgentInfo[]>([])
  const agentDefaults = ref({
    persona_id: '',
    model_id: '',
  })
  const agentRevision = ref('')
  const revision = ref('')
  let setupRevision: string | undefined
  let pluginUpdatesRevision: number | undefined
  const saving = ref(false)
  const savingArrangementSchedule = ref(false)
  const checkingUpdates = ref(false)
  const notice = ref<{ text: string; error: boolean } | null>(null)
  let toastTimer: ReturnType<typeof setTimeout>
  let epoch = 0
  const flights = new Map<string, Promise<void>>()
  function single(key: string, work: (generation: number) => Promise<void>) {
    const generation = epoch
    const name = generation + ':' + key
    const existing = flights.get(name)
    if (existing) return existing
    const promise = work(generation).finally(() => { if (flights.get(name) === promise) flights.delete(name) })
    flights.set(name, promise)
    return promise
  }
  const pending = computed(() => status.value?.queue.find((item) => item.status === 'pending')?.count || 0)
  const requiredSteps = computed(() =>
    Object.keys(setup.value?.completed || {}).filter((key) => !setup.value?.optional?.includes(key)),
  )
  const completed = computed(() => requiredSteps.value.filter((key) => setup.value?.completed[key]).length)
  const ready = computed(
    () => requiredSteps.value.length > 0 && completed.value === requiredSteps.value.length,
  )

  function toast(text: string, error = false) {
    notice.value = { text, error }
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => (notice.value = null), 3500)
  }
  async function refreshStatus(refreshCatalogs = false) {
    const generation = epoch
    await single('status', async generation => {
      const previousSchedule = status.value?.arrangement_schedule
      const data = await callApi('get', '/api/v1/status')
      if (generation !== epoch) return
      const currentSchedule = status.value?.arrangement_schedule
      if (currentSchedule && currentSchedule !== previousSchedule
          && currentSchedule.version > (data.arrangement_schedule?.version ?? 0)) {
        data.arrangement_schedule = currentSchedule
      }
      status.value = data
      if (config.value) config.value.enabled = data.enabled
      agents.value = agents.value.map(agent => ({ ...agent, ...data.agent_states?.[agent.id] }))
      plugins.value = plugins.value.map(plugin => ({ ...plugin, ...data.plugin_states?.[plugin.name] }))
    })
    const data = status.value
    if (generation !== epoch || !data) return
    const updates: Promise<void>[] = []
    const registryChanged = refreshCatalogs || data.registry_revision !== revision.value
    const pluginUpdatesChanged = refreshCatalogs || data.plugin_updates_revision !== pluginUpdatesRevision
    pluginUpdatesRevision = data.plugin_updates_revision
    if (registryChanged || pluginUpdatesChanged) updates.push(refreshRegistry())
    if (refreshCatalogs || data.registry_revision !== setupRevision) updates.push(refreshSetup(data.registry_revision))
    if (refreshCatalogs || data.agents_revision !== agentRevision.value) updates.push(refreshAgents())
    await Promise.all(updates)
  }
  function refreshSetup(registryRevision: string) {
    return single('setup', async generation => {
      const data = await api<Setup>('setup')
      if (generation !== epoch) return
      setup.value = data
      setupRevision = registryRevision
    })
  }
  function refreshAgents() {
    return single('agents', async generation => {
      const data = await callApi('get', '/api/v1/agents')
      if (generation !== epoch) return
      agents.value = data.items
      const main = data.items.find(item => item.id === 'main')
      if (config.value && main) config.value.enabled = main.enabled
      agentDefaults.value = data.defaults
      agentRevision.value = data.revision
    })
  }
  function refreshRegistry() {
    return single('registry', async generation => {
      const registry = await api<PluginRegistry>('plugin-registry')
      if (generation !== epoch) return
      const changed = JSON.stringify(pages.value) !== JSON.stringify(registry.pages)
      pages.value = registry.pages
      plugins.value = registry.plugins
      revision.value = registry.revision
      if (changed) await synchronizePluginRoutes(registry.pages)
    })
  }
  function refresh() {
    return single('refresh', async generation => {
      const [, settings, people] = await Promise.all([
        refreshStatus(true), callApi('get', '/api/v1/config'), callApi('get', '/api/v1/personas'),
      ])
      if (generation !== epoch) return
      config.value = settings
      personas.value = people
    })
  }
  async function togglePlugin(id: string, enabled: boolean) {
    saving.value = true
    try {
      await callApi('patch', '/api/v1/plugins/{identifier}', { path: { identifier: id }, body: { enabled } })
      epoch++
      await refresh()
      toast(enabled ? '已启用' : '已停用')
    } catch (error) {
      toast('切换失败', true)
      throw error
    } finally {
      saving.value = false
    }
  }
  async function login(token: string) {
    token = token.trim()
    const generation = ++epoch
    setSessionToken(token)
    try {
      await refresh()
      if (generation !== epoch) return
      rememberToken(token)
      authenticated.value = true
    } catch (error) {
      if (generation === epoch) logout(false)
      throw error
    }
  }
  function logout(forget = true) {
    epoch++
    clearToken(forget)
    authenticated.value = false
    status.value = null
    config.value = null
    setup.value = null
    setupRevision = undefined
    pages.value = []
    plugins.value = []
    personas.value = []
    agents.value = []
    agentRevision.value = ''
    agentDefaults.value = {
      persona_id: '',
      model_id: '',
    }
    revision.value = ''
    pluginUpdatesRevision = undefined
    void synchronizePluginRoutes([])
  }
  async function checkUpdates() {
    if (checkingUpdates.value) return null
    checkingUpdates.value = true
    try {
      const result = await api<UpdateCheckResult>('update-check/run', { method: 'POST' })
      const system = result.system
      const pluginCount = result.plugins?.available || 0
      const failed =
        Boolean(system?.error) ||
        Boolean(result.plugins?.error) ||
        Boolean(result.plugins?.failed_sources?.length)
      const messages: string[] = []
      const systemError = system?.error?.trim()
      if (systemError) {
        const detail = systemError.length > 80 ? systemError.slice(0, 80) + '…' : systemError
        messages.push('系统更新检查失败（' + detail + '）')
      } else if (system?.available && system.latest) {
        messages.push('发现新版本 v' + system.latest.version)
      } else {
        messages.push('系统已是最新')
      }
      if (result.plugins?.error) {
        const detail =
          result.plugins.error.length > 80 ? result.plugins.error.slice(0, 80) + '…' : result.plugins.error
        if (pluginCount > 0) messages.push('发现 ' + pluginCount + ' 个可更新插件')
        messages.push('插件更新检查失败（' + detail + '）')
      } else {
        if (pluginCount > 0) messages.push('发现 ' + pluginCount + ' 个可更新插件')
        else if (!result.plugins?.failed_sources?.length) messages.push('插件均已是最新')
        if (result.plugins?.failed_sources?.length) {
          const names = result.plugins.failed_sources.map((source) => source.name || source.id).join('、')
          messages.push('市场源 ' + names + ' 检查失败')
        }
      }
      toast(messages.join('，'), failed)
      if (status.value && typeof result.plugins?.revision === 'number') {
        status.value.plugin_updates_revision = result.plugins.revision
      }
      pluginUpdatesRevision = result.plugins?.revision
      await refreshRegistry().catch(() => {})
      return result
    } catch (error) {
      toast(error instanceof Error ? error.message : '检查更新失败', true)
      return null
    } finally {
      checkingUpdates.value = false
    }
  }
  async function save(section: string, values: Record<string, unknown>) {
    saving.value = true
    try {
      await api('config', { method: 'PATCH', body: { section, values } })
      epoch++
      await refresh()
      toast('已保存')
    } catch (error) {
      toast('保存失败', true)
      throw error
    } finally {
      saving.value = false
    }
  }
  async function setMainEnabled(enabled: boolean) {
    saving.value = true
    try {
      await callApi('patch', '/api/v1/agents/main/state', { body: { enabled } })
      epoch++
      await refresh()
    } finally {
      saving.value = false
    }
  }
  async function saveArrangementFrequency(definition: Partial<ArrangementFrequency>) {
    const schedule = status.value?.arrangement_schedule
    if (!schedule || savingArrangementSchedule.value) return
    const generation = epoch
    const endpoint = 'system/arrangements/config'
    const save = (version: number) => api<ArrangementCatalog['config']>(endpoint, {
      body: { action: 'save', definition, expected_version: version },
    })
    savingArrangementSchedule.value = true
    try {
      const result = await save(schedule.version).catch(async error => {
        if (!(error instanceof ApiError) || error.status !== 409 || generation !== epoch) throw error
        const latest = await api<ArrangementCatalog['config']>(endpoint)
        if (generation !== epoch) return latest
        return save(latest.version)
      })
      if (generation !== epoch || !status.value) return
      if (result.version >= (status.value.arrangement_schedule?.version ?? 0)) {
        const { enabled, interval_minutes, jitter_minutes } = result.data
        status.value.arrangement_schedule = { enabled, interval_minutes, jitter_minutes, version: result.version }
      }
    } catch (error) {
      if (generation !== epoch) return
      toast(error instanceof Error ? error.message : '自主规划更新失败', true)
      void refreshStatus().catch(() => {})
    } finally {
      savingArrangementSchedule.value = false
    }
  }
  function setArrangementScheduleEnabled(enabled: boolean) {
    return saveArrangementFrequency({ enabled })
  }
  return {
    agents,
    agentDefaults,
    refreshAgents,
    pages,
    plugins,
    personas,
    refreshRegistry,
    togglePlugin,
    authenticated,
    status,
    config,
    setup,
    saving,
    notice,
    pending,
    completed,
    requiredSteps,
    ready,
    toast,
    refreshStatus,
    refresh,
    login,
    logout,
    save,
    setMainEnabled,
    savingArrangementSchedule,
    checkingUpdates,
    checkUpdates,
    saveArrangementFrequency,
    setArrangementScheduleEnabled,
  }
})
