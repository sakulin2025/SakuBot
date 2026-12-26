<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api, ApiError, formatDate } from '../api'
import { useConsole } from '../stores/console'
import SecretInput from '../components/SecretInput.vue'
import WakePromptEditor from '../components/WakePromptEditor.vue'
import ThemeSwitcher from '../components/ThemeSwitcher.vue'
import ThemePalettePicker from '../components/ThemePalettePicker.vue'
import ArrangementScheduleSettings from './settings/ArrangementScheduleSettings.vue'
import ContextUsage from './settings/ContextUsage.vue'
import MemorySettings from './settings/MemorySettings.vue'
import ReinstallPlugins from './settings/ReinstallPlugins.vue'
import RestartSystemAction from './settings/RestartSystemAction.vue'
import WebSearchSettings from './settings/WebSearchSettings.vue'
import { rememberToken } from '../credentials'
import type { Configuration } from '../types'
import { provideSettingsSave, settingsChanges } from './settings/auto-save'
const store = useConsole()
const route = useRoute()
const router = useRouter()
const { dirty, error, saving, register, saveNow } = provideSettingsSave()
const groups = [
  { value: 'execution', label: '智能体执行' },
  { value: 'conversation', label: '唤醒与主对话' },
  { value: 'compression', label: '上下文' },
  { value: 'model-requests', label: '模型请求' },
  { value: 'memory', label: '长期记忆' },
  { value: 'theme', label: '主题' },
  { value: 'security', label: '系统维护' },
]
const activeGroup = ref(groups[0].value)
const showRuntimeForm = computed(() => !['theme', 'memory', 'security'].includes(activeGroup.value))
watch(() => route.query.tab, (tab) => {
  activeGroup.value = groups.find((group) => group.value === tab)?.value ?? groups[0].value
}, { immediate: true })
const values = reactive({
  wake_prompt_template: '',
  max_steps: 16,
  context_chars: 48000,
  agent_concurrency: 3,
  main_fork_tools_enabled: true,
  progress_reminder: { enabled: false, tool_threshold: 5, seconds_threshold: 30, mode: 'remind', prompt: '请使用 message_send 向当前主会话源简短说明刚刚完成了什么，以及接下来准备做什么。无需罗列工具，不要泄露当前会话源不应获知的信息。' },
  request_retry: { max_retries: 3, retry_notice: '刚刚开小差了，让我尝试重新集中注意力', exhausted_notice: '（睡着了）', fatal_notice: '没精力理你了…' },
  compression_notice: '稍等，脑子太乱了，给我点时间让我整理一下思绪',
  compression_enabled: true,
  compression_mode: 'llm_summary' as Configuration['compression_mode'],
  threshold: 80,
  idle_threshold: 40,
  compression_idle_min_minutes: 60,
  compression_idle_max_minutes: 90,
})
const capabilityNames: Record<string, string> = {
  text: '文字',
  image: '图片',
  video: '视频',
  file: '文件',
  audio: '语音',
  stream: '流式',
  tool: '工具调用',
  lifecycle: '生命周期',
}
interface ConversationSource {
  id: string
  name: string
  plugin_id: string
  connection_state?: string
  available: boolean
  trusted: boolean
  tool_events: boolean
  fallback: boolean
  builtin?: boolean
  reason: string
  capabilities: string[]
  last_used_at: number | null
}
const sources = ref<ConversationSource[]>([])
const trustBusy = ref<Record<string, boolean>>({})
async function setTrust(sourceId: string, trusted: boolean) {
  if (trustBusy.value[sourceId]) return
  trustBusy.value[sourceId] = true
  try {
    const result = await api<{ items: ConversationSource[]; current: string }>('conversation-sources/trust', {
      method: 'PUT', body: { source_id: sourceId, trusted },
    })
    sources.value = result.items
    currentSource.value = result.current
  } catch (exc) { store.toast(exc instanceof Error ? exc.message : '更新失败', true) }
  finally { trustBusy.value[sourceId] = false }
}
const toolEventsBusy = ref<Record<string, boolean>>({})
async function setToolEvents(sourceId: string, toolEvents: boolean) {
  if (toolEventsBusy.value[sourceId]) return
  toolEventsBusy.value[sourceId] = true
  try {
    const result = await api<{ items: ConversationSource[]; current: string }>('conversation-sources/tool-events', {
      method: 'PUT', body: { source_id: sourceId, tool_events: toolEvents },
    })
    sources.value = result.items
    currentSource.value = result.current
  } catch (exc) { store.toast(exc instanceof Error ? exc.message : '更新失败', true) }
  finally { toolEventsBusy.value[sourceId] = false }
}
const fallbackBusy = ref<Record<string, boolean>>({})
async function setFallback(sourceId: string, fallback: boolean) {
  if (fallbackBusy.value[sourceId]) return
  fallbackBusy.value[sourceId] = true
  try {
    const result = await api<{ items: ConversationSource[]; current: string }>('conversation-sources/fallback', {
      method: 'PUT', body: { source_id: sourceId, fallback },
    })
    sources.value = result.items
    currentSource.value = result.current
  } catch (exc) { store.toast(exc instanceof Error ? exc.message : '更新失败', true) }
  finally { fallbackBusy.value[sourceId] = false }
}
const endpointUrls = [
  { label: 'WebSocket', url: location.origin.replace(/^http/, 'ws') + '/api/conversation/ws' },
  { label: 'HTTP · SSE', url: location.origin + '/api/conversation/ask' },
]
async function copyEndpoint(url: string) {
  try { await navigator.clipboard.writeText(url); store.toast('已复制') }
  catch { store.toast('复制失败，请手动复制') }
}
const currentSource = ref('')
const routing = reactive<{ mode: 'intelligent'; endpoint_enabled: boolean; targets: string[]; ignore_parenthesized_messages: boolean; ignore_similar_messages: boolean; similar_message_threshold: number; similar_message_window_seconds: number; wake_insertion: 'queue' | 'next_boundary' | 'same_source_boundary'; same_source_priority: boolean; untrusted_source_template: string; source_change_enabled: boolean; source_change_mode: 'context' | 'temporary'; source_change_template: string }>({
  mode: 'intelligent',
  endpoint_enabled: false,
  targets: [],
  ignore_parenthesized_messages: false,
  ignore_similar_messages: false,
  similar_message_threshold: 80,
  similar_message_window_seconds: 60,
  wake_insertion: 'queue',
  same_source_priority: false,
  untrusted_source_template: '',
  source_change_enabled: false,
  source_change_mode: 'context',
  source_change_template: '',
})
let sourceTimer: ReturnType<typeof setInterval> | undefined
async function loadSources() {
  try {
    const data = await api<{ items: ConversationSource[]; current: string }>('conversation-sources')
    sources.value = data.items
    currentSource.value = data.current
  } catch {
    /* Keep last known source list. */
  }
}
onMounted(() => {
  void loadSources()
  sourceTimer = setInterval(loadSources, 3000)
  window.addEventListener('beforeunload', onBeforeUnload)
})
onUnmounted(() => {
  clearInterval(sourceTimer)
  window.removeEventListener('beforeunload', onBeforeUnload)
})
onBeforeRouteLeave(async () => {
  await saveNow()
  if (dirty.value && !error.value) await saveNow()
})
function onBeforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || saving.value) event.preventDefault()
}
const clearDialog = ref(false)
const clearConfirmation = ref('')
const clearBusy = ref(false)
const clearError = ref('')
function openClearDialog() {
  clearConfirmation.value = ''
  clearError.value = ''
  clearDialog.value = true
}
function closeClearDialog() {
  if (!clearBusy.value) clearDialog.value = false
}
async function clearContext() {
  if (clearConfirmation.value !== '清除' || clearBusy.value) return
  clearBusy.value = true
  clearError.value = ''
  try {
    await api('chat/clear-context', { body: { confirmation: clearConfirmation.value } })
    clearDialog.value = false
    store.toast('主对话上下文已清除')
  } catch (exc) {
    clearError.value =
      exc instanceof ApiError && exc.status === 409 ? '主对话正在运行或有待处理消息' : '清除失败'
  } finally {
    clearBusy.value = false
  }
}
function settingsDraft() {
  return {
    wake_prompt_template: values.wake_prompt_template,
    max_steps: values.max_steps,
    context_chars: values.context_chars,
    agent_concurrency: values.agent_concurrency,
    main_fork_tools_enabled: values.main_fork_tools_enabled,
    progress_reminder: { ...values.progress_reminder },
    request_retry: { ...values.request_retry },
    compression_notice: values.compression_notice,
    compression_enabled: values.compression_enabled,
    compression_mode: values.compression_mode,
    compression_threshold: values.threshold / 100,
    compression_idle_threshold: values.idle_threshold / 100,
    compression_idle_min_minutes: values.compression_idle_min_minutes,
    compression_idle_max_minutes: values.compression_idle_max_minutes,
    conversation: { ...routing, targets: [...routing.targets] },
  }
}
const saved = shallowRef<ReturnType<typeof settingsDraft>>()
function changedSettings() {
  if (!saved.value) return null
  const changes = settingsChanges(settingsDraft(), saved.value)
  return Object.keys(changes).length ? changes : null
}
watch(() => store.config, (config) => {
  if (!config || changedSettings()) return
  Object.assign(values, {
    wake_prompt_template: config.wake_prompt_template,
    max_steps: config.max_steps,
    context_chars: config.context_chars,
    agent_concurrency: config.agent_concurrency,
    main_fork_tools_enabled: config.main_fork_tools_enabled ?? true,
    progress_reminder: { ...values.progress_reminder, ...config.progress_reminder },
    request_retry: { ...values.request_retry, ...config.request_retry },
    compression_notice: config.compression_notice,
    compression_enabled: config.compression_enabled,
    compression_mode: config.compression_mode ?? 'llm_summary',
    threshold: config.compression_threshold * 100,
    idle_threshold: (config.compression_idle_threshold ?? 0.4) * 100,
    compression_idle_min_minutes: config.compression_idle_min_minutes ?? 60,
    compression_idle_max_minutes: config.compression_idle_max_minutes ?? 90,
  })
  if (config.conversation) Object.assign(routing, { ...config.conversation, targets: [...config.conversation.targets] })
  saved.value = settingsDraft()
}, { immediate: true })
register(changedSettings, async (changes) => {
  const result = await api<{ config: Configuration }>('config', {
    method: 'PATCH', body: { section: 'settings', values: changes },
  })
  saved.value = { ...saved.value!, ...changes }
  store.config = result.config
}, () => {
  if (document.querySelector('#runtime-settings :invalid')) return '请检查设置中的无效输入'
  if (values.compression_idle_min_minutes > values.compression_idle_max_minutes) return '最短闲时不能大于最长闲时'
  return ''
})

const token = reactive({ value: '', confirmation: '' })
const tokenBusy = ref(false)
const tokenError = computed(() => token.value && token.confirmation && token.value !== token.confirmation ? '两次输入不一致' : '')
register(() => token.value || token.confirmation ? { ...token } : null, async (snapshot) => {
  tokenBusy.value = true
  try {
    await api('admin-token', { method: 'PATCH', body: { token: snapshot.value } })
    rememberToken(snapshot.value)
    if (token.value === snapshot.value && token.confirmation === snapshot.confirmation) {
      token.value = ''
      token.confirmation = ''
    }
  } finally {
    tokenBusy.value = false
  }
}, () => tokenError.value || (!/^[!-~]{1,256}$/.test(token.value) ? '请输入有效的新令牌' : !token.confirmation ? '请确认新令牌' : ''))

const savingStatus = computed(() => saving.value || Object.values(trustBusy.value).some(Boolean))
const statusLabel = computed(() => savingStatus.value ? '保存中' : error.value || (dirty.value ? '待保存' : '已保存'))

function changeGroup(group: string) {
  const tab = group === groups[0].value ? undefined : group
  if (route.query.tab !== tab) void router.replace({ query: { ...route.query, tab } })
  window.scrollTo(0, 0)
}

</script>
<template>
  <div class="runtime-layout">
    <STabs v-model="activeGroup" :items="groups" variant="segmented" sticky @change="changeGroup">
      <KeepAlive>
        <ArrangementScheduleSettings v-if="activeGroup === 'conversation'" class="settings-group conversation-arrangement" />
      </KeepAlive>
      <SForm
        v-show="showRuntimeForm"
        id="runtime-settings"
        @submit="saveNow"
      >
        <section v-show="activeGroup === 'execution'" class="settings-group" data-settings-group="execution">
          <SCard title="执行参数">
            <div class="form-body">
              <div class="form-row">
                <SFormItem label="每轮最大工具调用轮数" for="max-steps">
                  <SInput
                    id="max-steps"
                    v-model.number="values.max_steps"
                    type="number"
                    min="1"
                    max="64"
                    required
                  />
                </SFormItem>
                <SFormItem label="Agent 最大并发数" for="concurrency">
                  <SInput
                    id="concurrency"
                    v-model.number="values.agent_concurrency"
                    type="number"
                    min="1"
                    max="8"
                    required
                  />
                </SFormItem>
              </div>
              <div class="settings-row">
                <label id="main-fork-tools-enabled">主智能体副本可使用专属工具</label>
                <SSwitch v-model="values.main_fork_tools_enabled" aria-labelledby="main-fork-tools-enabled" />
              </div>
            </div>
          </SCard>
          <SCard title="汇报进度提醒">
            <div class="form-body">
              <div class="settings-row">
                <label id="progress-enabled">汇报进度提醒</label>
                <SSwitch v-model="values.progress_reminder.enabled" aria-labelledby="progress-enabled" />
              </div>
              <template v-if="values.progress_reminder.enabled">
                <SFormItem label="提醒工具调用量阈值" for="progress-count">
                  <SInput id="progress-count" v-model.number="values.progress_reminder.tool_threshold" type="number" min="1" max="1000" required />
                </SFormItem>
                <SFormItem label="累计工具耗时阈值（秒）" for="progress-seconds">
                  <SInput id="progress-seconds" v-model.number="values.progress_reminder.seconds_threshold" type="number" min="1" max="86400" required />
                </SFormItem>
                <SFormItem label="要求模式" for="progress-mode">
                  <SSelect id="progress-mode" v-model="values.progress_reminder.mode"><option value="remind">提醒</option><option value="require">强制</option></SSelect>
                </SFormItem>
                <SFormItem label="提示词" for="progress-prompt">
                  <STextarea id="progress-prompt" v-model="values.progress_reminder.prompt" :rows="4" maxlength="10000" required />
                </SFormItem>
              </template>
            </div>
          </SCard>
        </section>
        <section v-show="activeGroup === 'conversation'" class="settings-group" data-settings-group="conversation">
          <WakePromptEditor v-model="values.wake_prompt_template" />
          <SCard title="主对话">
            <div class="form-body">
              <SFormItem label="消息唤醒方式" for="wake-insertion">
                <SSelect id="wake-insertion" v-model="routing.wake_insertion">
                  <option value="queue">加入队列</option>
                  <option value="next_boundary">在安全位置插入</option>
                  <option value="same_source_boundary">同源时在安全位置插入</option>
                </SSelect>
              </SFormItem>
              <div v-if="routing.wake_insertion === 'same_source_boundary'" class="settings-row">
                <label id="same-source-priority-label">同源优先插入</label>
                <SSwitch v-model="routing.same_source_priority" aria-labelledby="same-source-priority-label" />
              </div>
              <div class="settings-row">
                <label id="endpoint-label">会话端点</label>
                <SSwitch v-model="routing.endpoint_enabled" aria-labelledby="endpoint-label" />
              </div>
              <template v-if="routing.endpoint_enabled">
                <div v-for="item in endpointUrls" :key="item.label" class="settings-row endpoint-address">
                  <label>{{ item.label }}</label>
                  <code>{{ item.url }}</code>
                  <SButton type="button" @click="copyEndpoint(item.url)">复制</SButton>
                </div>
              </template>
              <div class="settings-row">
                <label id="ignore-parenthesized-messages-label">忽略括号包裹的文字消息</label>
                <SSwitch v-model="routing.ignore_parenthesized_messages" aria-labelledby="ignore-parenthesized-messages-label" />
              </div>
              <div class="settings-row">
                <label id="ignore-similar-messages-label">忽略相似文字消息</label>
                <SSwitch v-model="routing.ignore_similar_messages" aria-labelledby="ignore-similar-messages-label" />
              </div>
              <template v-if="routing.ignore_similar_messages">
                <div class="form-row">
                  <SFormItem label="相似度阈值 (%)" for="similar-message-threshold">
                    <SInput id="similar-message-threshold" v-model.number="routing.similar_message_threshold" type="number" min="1" max="100" required />
                  </SFormItem>
                  <SFormItem label="时间窗口（秒）" for="similar-message-window">
                    <SInput id="similar-message-window" v-model.number="routing.similar_message_window_seconds" type="number" min="1" max="86400" required />
                  </SFormItem>
                </div>
              </template>
              <SFormItem label="当前响应源">
                <span>{{ sources.find((item) => item.id === currentSource)?.name || currentSource || '—' }}</span>
              </SFormItem>
              <div v-if="sources.length" class="settings-table">
                <STable>
                  <thead>
                    <tr>
                      <th>对话源</th>
                      <th>支持的消息类型</th>
                      <th>可用性</th>
                      <th>最近使用</th>
                      <th>降级目标</th>
                      <th>信任</th>
                      <th>同步工具调用</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="source in sources" :key="source.id">
                      <td>{{ source.name }}</td>
                      <td>{{ source.capabilities.map((key) => capabilityNames[key] || key).join(' · ') || '—' }}</td>
                      <td><span :title="source.available === false ? source.reason : ''">{{ source.connection_state ? (source.available ? '已连接' : '未连接') : (source.available === false ? '不可用' : '可用') }}</span></td>
                      <td>{{ formatDate(source.last_used_at) }}</td>
                      <td @change.stop @input.stop><SSwitch :model-value="source.fallback" :disabled="fallbackBusy[source.id] || source.builtin" :aria-label="`降级目标 ${source.name}`" @update:model-value="setFallback(source.id, $event)" /></td>
                      <td @change.stop @input.stop><SSwitch :model-value="source.trusted" :disabled="trustBusy[source.id] || source.builtin" :aria-label="`信任 ${source.name}`" @update:model-value="setTrust(source.id, $event)" /></td>
                      <td @change.stop @input.stop>
                        <SSwitch v-if="source.capabilities.includes('tool')" :model-value="source.tool_events" :disabled="toolEventsBusy[source.id] || source.builtin" :aria-label="`同步工具调用 ${source.name}`" @update:model-value="setToolEvents(source.id, $event)" />
                        <span v-else>—</span>
                      </td>
                    </tr>
                  </tbody>
                </STable>
              </div>
              <SEmpty v-else label="暂无对话源" />
            </div>
          </SCard>
          <WakePromptEditor v-model="routing.source_change_template" kind="source_change" title="主会话源变更提醒">
            <template #controls>
              <div class="settings-row"><label>启用</label><SSwitch v-model="routing.source_change_enabled" /></div>
              <SFormItem label="插入模式">
                <SSelect v-model="routing.source_change_mode" :disabled="!routing.source_change_enabled">
                  <option value="context">上下文</option><option value="temporary">临时</option>
                </SSelect>
              </SFormItem>
            </template>
          </WakePromptEditor>
          <WakePromptEditor v-model="routing.untrusted_source_template" kind="source_risk" title="不可信来源风险警告" />
        </section>
        <section v-show="activeGroup === 'compression'" class="settings-group" data-settings-group="compression">
          <SCard title="上下文压缩">
            <div class="form-body">
              <ContextUsage />
              <SFormItem label="上下文字符预算" for="context-budget">
                <SInput
                  id="context-budget"
                  v-model.number="values.context_chars"
                  type="number"
                  min="8000"
                  max="200000"
                  required
                />
              </SFormItem>
              <div class="settings-row">
                <label id="compression-label">自动压缩</label>
                <SSwitch
                  v-model="values.compression_enabled"
                  aria-labelledby="compression-label"
                />
              </div>
              <SFormItem label="压缩模式" for="compression-mode">
                <SSelect id="compression-mode" v-model="values.compression_mode">
                  <option value="llm_summary">LLM 摘要</option>
                  <option value="truncate">直接截断</option>
                </SSelect>
              </SFormItem>
              <SFormItem label="常规阈值压缩提示消息" for="compression-notice">
                <STextarea id="compression-notice" v-model="values.compression_notice" rows="3" maxlength="2000" />
              </SFormItem>
              <SFormItem label="常规压缩触发比例 (%)" for="compression-threshold">
                <SInput
                  id="compression-threshold"
                  v-model.number="values.threshold"
                  type="number"
                  min="10"
                  max="95"
                  step="1"
                  required
                  :disabled="!values.compression_enabled"
                />
              </SFormItem>
              <SFormItem label="闲时压缩触发比例 (%)" for="idle-compression-threshold">
                <SInput id="idle-compression-threshold" v-model.number="values.idle_threshold"
                  type="number" min="10" max="95" step="1" required :disabled="!values.compression_enabled" />
              </SFormItem>
              <div class="form-row">
                <SFormItem label="最短闲时（分钟）" for="idle-compression-min">
                  <SInput id="idle-compression-min" v-model.number="values.compression_idle_min_minutes"
                    type="number" min="1" max="1440" step="any" required :disabled="!values.compression_enabled" />
                </SFormItem>
                <SFormItem label="最长闲时（分钟）" for="idle-compression-max">
                  <SInput id="idle-compression-max" v-model.number="values.compression_idle_max_minutes"
                    type="number" min="1" max="1440" step="any" required :disabled="!values.compression_enabled" />
                </SFormItem>
              </div>
            </div>
          </SCard>
        </section>
        <section v-show="activeGroup === 'model-requests'" class="settings-group" data-settings-group="model-requests">
          <SCard title="模型请求重试">
            <div class="form-body">
              <SFormItem label="最大重试次数" for="request-retries">
                <SInput id="request-retries" v-model.number="values.request_retry.max_retries" type="number" min="0" max="10" required />
              </SFormItem>
              <SFormItem label="可重试失败提示（仅首次）" for="retry-notice">
                <STextarea id="retry-notice" v-model="values.request_retry.retry_notice" rows="2" maxlength="2000" />
              </SFormItem>
              <SFormItem label="重试次数耗尽提示" for="retry-exhausted">
                <STextarea id="retry-exhausted" v-model="values.request_retry.exhausted_notice" rows="2" maxlength="2000" />
              </SFormItem>
              <SFormItem label="不可重试失败提示" for="retry-fatal">
                <STextarea id="retry-fatal" v-model="values.request_retry.fatal_notice" rows="2" maxlength="2000" />
              </SFormItem>
            </div>
          </SCard>
        </section>
      </SForm>
      <KeepAlive>
        <WebSearchSettings v-if="activeGroup === 'execution'" />
        <MemorySettings v-else-if="activeGroup === 'memory'" />
      </KeepAlive>
      <section v-show="activeGroup === 'theme'" class="settings-group" data-settings-group="theme">
        <SCard>
          <div class="form-body">
            <div class="theme-control">
              <span class="theme-row-label">外观模式</span>
              <ThemeSwitcher labeled />
            </div>
            <ThemePalettePicker />
          </div>
        </SCard>
      </section>
      <section v-show="activeGroup === 'security'" class="settings-group" data-settings-group="security">
        <SCard v-if="activeGroup === 'security'">
          <div class="form-body">
            <RestartSystemAction />
          </div>
        </SCard>
        <ReinstallPlugins v-if="activeGroup === 'security'" />
        <SCard title="管理令牌">
          <SForm class="form-body security-form" :disabled="tokenBusy" @submit="saveNow">
            <SFormItem label="新令牌" for="new-admin-token" required>
              <SecretInput
                id="new-admin-token"
                v-model="token.value"
                required
                :maxlength="256"
                pattern="[!-~]+"
              />
            </SFormItem>
            <SFormItem label="确认令牌" for="confirm-admin-token" :error="tokenError" required>
              <SecretInput
                id="confirm-admin-token"
                v-model="token.confirmation"
                required
                :maxlength="256"
                pattern="[!-~]+"
              />
            </SFormItem>
          </SForm>
        </SCard>
        <SCard id="danger" title="危险操作" class="danger-zone">
          <div class="form-body">
            <SButton type="button" variant="danger" @click="openClearDialog">清除主对话上下文</SButton>
          </div>
        </SCard>
      </section>
    </STabs>
    <Teleport to="body">
      <div class="floating-actions runtime-save">
        <span class="save-status" :class="{ 'save-error': error && !savingStatus }" role="status">{{ statusLabel }}</span>
        <SButton type="button" :variant="dirty ? 'primary' : 'default'"
          :disabled="!dirty" :loading="savingStatus" icon="check" @click="saveNow">保存设置</SButton>
      </div>
    </Teleport>
    <SDialog :open="clearDialog" title="确认清除主对话上下文" @close="closeClearDialog">
      <SForm id="clear-main-context" @submit="clearContext">
        <SFormItem label="输入「清除」" for="clear-confirmation" :error="clearError" required>
          <SInput
            id="clear-confirmation"
            v-model="clearConfirmation"
            autocomplete="off"
            :disabled="clearBusy"
            required
          />
        </SFormItem>
      </SForm>
      <template #footer>
        <SButton type="button" :disabled="clearBusy" @click="closeClearDialog">取消</SButton>
        <SButton
          type="submit"
          form="clear-main-context"
          variant="danger"
          :loading="clearBusy"
          :disabled="clearConfirmation !== '清除'"
        >
          确认清除
        </SButton>
      </template>
    </SDialog>
  </div>
</template>

<style scoped>
.runtime-layout {
  width: 100%;
  max-width: 820px;
  margin-inline: auto;
}
.settings-group {
  display: grid;
  gap: 12px;
}
.endpoint-address code { overflow-wrap: anywhere; user-select: all; font-size: 12px; }
.conversation-arrangement { margin-bottom: 12px; }
.settings-group :deep(.form-body) {
  display: grid;
  gap: 16px;
  padding: 18px 22px;
}
.settings-group :deep(.form-body > .s-button) { justify-self: start; }
.settings-group :deep(.form-row) { margin: 0; }
.settings-table {
  min-width: 0;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--s-control-radius);
}
.theme-control {
  display: grid;
  grid-template-columns: 9em minmax(0, 1fr);
  align-items: center;
  gap: 12px;
}
.theme-row-label { font-weight: 600; }
.danger-zone { border-color: var(--negative-border); }
.save-status {
  align-self: center;
  color: var(--muted);
  font-size: 12px;
}
.save-error { color: var(--negative); }
@media (max-width: 700px) {
  .settings-group :deep(.form-body) { padding: 16px; }
  .settings-group :deep(.form-row), .theme-control { grid-template-columns: minmax(0, 1fr); }
}
</style>
