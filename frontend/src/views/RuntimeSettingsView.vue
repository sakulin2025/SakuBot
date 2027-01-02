<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api, ApiError, formatDate } from '../api'
import { useConsole } from '../stores/console'
import AdminTokenAction from './settings/AdminTokenAction.vue'
import WakePromptEditor from '../components/WakePromptEditor.vue'
import ThemeSwitcher from '../components/ThemeSwitcher.vue'
import ThemePalettePicker from '../components/ThemePalettePicker.vue'
import ArrangementScheduleSettings from './settings/ArrangementScheduleSettings.vue'
import ContextUsage from './settings/ContextUsage.vue'
import MemorySettings from './settings/MemorySettings.vue'
import CheckUpdatesAction from './settings/CheckUpdatesAction.vue'
import RestartSystemAction from './settings/RestartSystemAction.vue'
import WebSearchSettings from './settings/WebSearchSettings.vue'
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
  { value: 'memory', label: '长期记忆' },
  { value: 'theme', label: '主题' },
  { value: 'security', label: '系统维护' },
]
const activeGroup = ref(groups[0].value)
const showRuntimeForm = computed(() => !['theme', 'memory', 'security'].includes(activeGroup.value))
watch(() => route.query.tab, (tab) => {
  activeGroup.value = groups.find((group) => group.value === tab)?.value ?? groups[0].value
}, { immediate: true })
const zoneNames = ref<string[]>([])
watch(activeGroup, async (group) => {
  if (group !== 'security' || zoneNames.value.length) return
  try {
    zoneNames.value = await api<string[]>('timezones')
  } catch {
    store.toast('时区列表加载失败')
  }
}, { immediate: true })
const values = reactive({
  timezone: 'UTC',
  wake_prompt_template: '',
  max_steps: 16,
  unlimited_steps: false,
  context_chars: 1_048_576,
  agent_concurrency: 3,
  main_fork_tools_enabled: true,
  progress_reminder: { enabled: true, tool_threshold: 10, seconds_threshold: 60, mode: 'remind', prompt: '请使用 message_send 向当前主会话源简短说明刚刚完成了什么，以及接下来准备做什么。无需罗列工具，不要泄露当前会话源不应获知的信息。' },
  request_retry: { max_retries: 3 },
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
  { label: '持续对话端点', url: location.origin.replace(/^http/, 'ws') + '/api/conversation/ws' },
  { label: '文件资源上传端点', url: location.origin + '/api/conversation/uploads' },
  { label: '单轮对话端点', url: location.origin + '/api/conversation/ask' },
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
function toggleUnlimited(enabled: boolean) {
  if (enabled && (!Number.isInteger(values.max_steps) || values.max_steps < 1 || values.max_steps > 64)) {
    values.max_steps = store.config?.max_steps ?? 16
  }
  values.unlimited_steps = enabled
}
function settingsDraft() {
  return {
    timezone: values.timezone,
    wake_prompt_template: values.wake_prompt_template,
    max_steps: values.max_steps,
    unlimited_steps: values.unlimited_steps,
    context_chars: values.context_chars,
    agent_concurrency: values.agent_concurrency,
    main_fork_tools_enabled: values.main_fork_tools_enabled,
    progress_reminder: { ...values.progress_reminder },
    request_retry: { ...values.request_retry },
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
    timezone: config.timezone,
    wake_prompt_template: config.wake_prompt_template,
    max_steps: config.max_steps,
    unlimited_steps: config.unlimited_steps,
    context_chars: config.context_chars,
    agent_concurrency: config.agent_concurrency,
    main_fork_tools_enabled: config.main_fork_tools_enabled ?? true,
    progress_reminder: { ...values.progress_reminder, ...config.progress_reminder },
    request_retry: { ...values.request_retry, ...config.request_retry },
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
          <SSettingsGroup title="执行参数">
            <div class="form-body">

                <SFormItem icon="tasks" label="每轮最大工具调用轮数" for="max-steps">
                  <div class="step-limit">
                    <SInput
                      id="max-steps"
                      v-model.number="values.max_steps"
                      type="number"
                      min="1"
                      max="64"
                      :disabled="values.unlimited_steps"
                      required
                    />
                    <SSwitch :model-value="values.unlimited_steps" label="无上限" @update:model-value="toggleUnlimited" />
                    <span>无上限</span>
                  </div>
                </SFormItem>
                <SFormItem icon="people" label="Agent 最大并发数" for="concurrency">
                  <SInput
                    id="concurrency"
                    v-model.number="values.agent_concurrency"
                    type="number"
                    min="1"
                    max="8"
                    required
                  />
                </SFormItem>
                <SFormItem icon="refresh" label="模型最大重试次数" description="模型请求失败后最多重试的次数" for="request-retries">
                  <SInput id="request-retries" v-model.number="values.request_retry.max_retries" type="number" min="0" max="10" required />
                </SFormItem>

              <SFormItem label-id="main-fork-tools-enabled" icon="persona" label="主智能体副本可使用专属工具">
                <SSwitch v-model="values.main_fork_tools_enabled" aria-labelledby="main-fork-tools-enabled" />
              </SFormItem>
            </div>
          </SSettingsGroup>
          <SSettingsGroup title="汇报进度提醒">
            <div class="form-body">
              <SFormItem label-id="progress-enabled" icon="bell" label="汇报进度提醒" description="防止 Agent 持续闷声进入长时工作状态而不汇报">
                <SSwitch v-model="values.progress_reminder.enabled" aria-labelledby="progress-enabled" />
              </SFormItem>
              <template v-if="values.progress_reminder.enabled">
                <SFormItem icon="tasks" label="提醒工具调用量阈值" description="控制 Agent 闷声连续调用多少次工具后要求其汇报" for="progress-count">
                  <SInput id="progress-count" v-model.number="values.progress_reminder.tool_threshold" type="number" min="1" max="1000" required />
                </SFormItem>
                <SFormItem icon="clock" label="累计工具耗时阈值（秒）" description="控制 Agent 闷声调用多久工具后要求其汇报" for="progress-seconds">
                  <SInput id="progress-seconds" v-model.number="values.progress_reminder.seconds_threshold" type="number" min="1" max="86400" required />
                </SFormItem>
                <SFormItem icon="settings" label="要求模式" description="设定为 强制 时，Agent 将必须汇报才能继续完成工作" for="progress-mode">
                  <SSelect id="progress-mode" v-model="values.progress_reminder.mode"><option value="remind">提醒</option><option value="require">强制</option></SSelect>
                </SFormItem>
                <SFormItem icon="edit" label="提示词" for="progress-prompt">
                  <STextarea id="progress-prompt" v-model="values.progress_reminder.prompt" :rows="4" maxlength="10000" required />
                </SFormItem>
              </template>
            </div>
          </SSettingsGroup>
        </section>
        <section v-show="activeGroup === 'conversation'" class="settings-group" data-settings-group="conversation">
          <WakePromptEditor v-model="values.wake_prompt_template" />
          <SSettingsGroup title="主对话">
            <div class="form-body">
              <SFormItem icon="chat" label="消息唤醒方式" for="wake-insertion">
                <SSelect id="wake-insertion" v-model="routing.wake_insertion">
                  <option value="queue">加入队列</option>
                  <option value="next_boundary">在安全位置插入</option>
                  <option value="same_source_boundary">同源时在安全位置插入</option>
                </SSelect>
              </SFormItem>
              <SFormItem v-if="routing.wake_insertion === 'same_source_boundary'" label-id="same-source-priority-label" icon="arrow" label="同源优先插入">
                <SSwitch v-model="routing.same_source_priority" aria-labelledby="same-source-priority-label" />
              </SFormItem>
              <SFormItem label-id="endpoint-label" icon="connection" label="对外会话端点">
                <template #description>在你的其他 App 中访问你的智能体，具体可以参阅 <a href="https://github.com/sakulin2025/SakuBot/blob/main/docs/conversation-endpoint.md" target="_blank" rel="noopener noreferrer">对外文档</a></template>
                <SSwitch v-model="routing.endpoint_enabled" aria-labelledby="endpoint-label" />
              </SFormItem>
              <template v-if="routing.endpoint_enabled">
                <SFormItem v-for="item in endpointUrls" :key="item.label" class="endpoint-address"><template #label>{{ item.label }}</template>
                  <code>{{ item.url }}</code>
                  <SButton type="button" @click="copyEndpoint(item.url)">复制</SButton>
                </SFormItem>
              </template>
              <SFormItem label-id="ignore-parenthesized-messages-label" icon="hidden" label="忽略括号包裹的文字消息" description="忽略部分 LLM 习惯的使用括号代替心里话的发言">
                <SSwitch v-model="routing.ignore_parenthesized_messages" aria-labelledby="ignore-parenthesized-messages-label" />
              </SFormItem>
              <SFormItem label-id="ignore-similar-messages-label" icon="copy" label="忽略相似文字消息" description="在指定时间内跳过与上一条文字消息相似的回复">
                <SSwitch v-model="routing.ignore_similar_messages" aria-labelledby="ignore-similar-messages-label" />
              </SFormItem>
              <template v-if="routing.ignore_similar_messages">

                  <SFormItem icon="settings" label="相似度阈值 (%)" for="similar-message-threshold">
                    <SInput id="similar-message-threshold" v-model.number="routing.similar_message_threshold" type="number" min="1" max="100" required />
                  </SFormItem>
                  <SFormItem icon="clock" label="时间窗口（秒）" for="similar-message-window">
                    <SInput id="similar-message-window" v-model.number="routing.similar_message_window_seconds" type="number" min="1" max="86400" required />
                  </SFormItem>

              </template>
              <SFormItem icon="send" label="当前响应源" description="活跃会话源不可用时，自动在其他作为 降级目标 的会话源当中尝试发送">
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
                      <th>发送工具调用过程</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="source in sources" :key="source.id">
                      <td>{{ source.name }}</td>
                      <td>{{ source.capabilities.map((key) => capabilityNames[key] || key).join(' · ') || '—' }}</td>
                      <td><span :title="source.available === false ? source.reason : ''">{{ source.connection_state ? (source.available ? '已连接' : '未连接') : (source.available === false ? '不可用' : '可用') }}</span></td>
                      <td>{{ formatDate(source.last_used_at) }}</td>
                      <td @change.stop @input.stop><SSwitch :model-value="source.fallback" :disabled="fallbackBusy[source.id] || trustBusy[source.id] || !source.trusted || source.builtin" :aria-label="`降级目标 ${source.name}`" @update:model-value="setFallback(source.id, $event)" /></td>
                      <td @change.stop @input.stop><SSwitch :model-value="source.trusted" :disabled="trustBusy[source.id] || source.builtin" :aria-label="`信任 ${source.name}`" @update:model-value="setTrust(source.id, $event)" /></td>
                      <td @change.stop @input.stop>
                        <SSwitch v-if="source.capabilities.includes('tool')" :model-value="source.tool_events" :disabled="toolEventsBusy[source.id] || source.builtin" :aria-label="`发送工具调用过程 ${source.name}`" @update:model-value="setToolEvents(source.id, $event)" />
                        <span v-else>—</span>
                      </td>
                    </tr>
                  </tbody>
                </STable>
              </div>
              <SEmpty v-else label="暂无对话源" />
            </div>
          </SSettingsGroup>
          <WakePromptEditor v-model="routing.source_change_template" kind="source_change" title="主会话源变更提醒">
            <template #controls>
              <SFormItem label="启用" description="系统将会在会话源变更时提醒 Agent 重新判断安全边界。切换到指定为 降级目标 的会话源时不会发送"><SSwitch v-model="routing.source_change_enabled" /></SFormItem>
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
          <SSettingsGroup title="上下文压缩">
            <div class="form-body">
              <ContextUsage />
              <SFormItem icon="memory" label="默认最大上下文" description="模型未设置上下文窗口且无法自动识别时，使用此 Token 数计算压缩阈值" for="context-budget">
                <SInput
                  id="context-budget"
                  v-model.number="values.context_chars"
                  type="number"
                  min="8000"
                  required
                />
              </SFormItem>
              <SFormItem label-id="compression-label" icon="activity" label="自动压缩" description="关闭时，仅在上下文超出模型窗口时，按轮次从最早的对话开始截断，保留当前任务">
                <SSwitch
                  v-model="values.compression_enabled"
                  aria-labelledby="compression-label"
                />
              </SFormItem>
              <SFormItem icon="settings" label="压缩模式" for="compression-mode">
                <SSelect id="compression-mode" v-model="values.compression_mode">
                  <option value="llm_summary">LLM 摘要</option>
                  <option value="truncate">直接截断</option>
                </SSelect>
              </SFormItem>
              <SFormItem icon="activity" label="常规压缩触发比例 (%)" description="活跃时，上下文超过该值将触发自动压缩" for="compression-threshold">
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
              <SFormItem icon="clock" label="闲时压缩触发比例 (%)" description="空闲时，上下文超过该值将触发自动压缩" for="idle-compression-threshold">
                <SInput id="idle-compression-threshold" v-model.number="values.idle_threshold"
                  type="number" min="10" max="95" step="1" required :disabled="!values.compression_enabled" />
              </SFormItem>

              <SFormItem icon="clock" label="闲时随机范围（分钟）" description="Agent 连续一段时间未唤醒时，将会进入空闲状态" for="idle-compression-min">
                <div class="setting-range">
                  <SInput id="idle-compression-min" v-model.number="values.compression_idle_min_minutes"
                    aria-label="最短闲时（分钟）" type="number" min="1" max="1440" step="any" required :disabled="!values.compression_enabled" />
                  <span aria-hidden="true">至</span>
                  <SInput id="idle-compression-max" v-model.number="values.compression_idle_max_minutes"
                    aria-label="最长闲时（分钟）" type="number" min="1" max="1440" step="any" required :disabled="!values.compression_enabled" />
                </div>
              </SFormItem>

            </div>
          </SSettingsGroup>
        </section>
      </SForm>
      <KeepAlive>
        <WebSearchSettings v-if="activeGroup === 'execution'" />
        <MemorySettings v-else-if="activeGroup === 'memory'" />
      </KeepAlive>
      <section v-show="activeGroup === 'theme'" class="settings-group" data-settings-group="theme">
        <SSettingsGroup>
          <div class="form-body">
            <SFormItem label="外观模式" icon="sun">
              <ThemeSwitcher labeled />
            </SFormItem>
            <SFormItem label="配色"><ThemePalettePicker /></SFormItem>
          </div>
        </SSettingsGroup>
      </section>
      <section v-show="activeGroup === 'security'" class="settings-group" data-settings-group="security">
        <SSettingsGroup title="时间">
          <div class="form-body">
            <SFormItem icon="clock" label="时区" for="system-timezone">
              <SSelect id="system-timezone" v-model="values.timezone" filterable :disabled="!zoneNames.length">
                <option v-for="zone in zoneNames.length ? zoneNames : [values.timezone]" :key="zone" :value="zone">{{ zone }}</option>
              </SSelect>
            </SFormItem>
          </div>
        </SSettingsGroup>
        <SSettingsGroup v-if="activeGroup === 'security'">
          <div class="form-body">
            <CheckUpdatesAction />
            <RestartSystemAction />
            <AdminTokenAction />
          </div>
        </SSettingsGroup>
        <SSettingsGroup id="danger" title="危险操作" class="danger-zone">
          <div class="form-body">
            <SFormItem icon="trash" label="清除主对话上下文"
              description="你的 Agent 将会忘记最近与你的交流，如果完成了 长期记忆 设置，长期记忆将会保留">
              <SButton type="button" variant="danger" @click="openClearDialog">清除</SButton>
            </SFormItem>
          </div>
        </SSettingsGroup>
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
.settings-group :deep(.form-body > .s-button) { justify-self: start; }
.settings-group :deep(.form-row) { margin: 0; }
.step-limit { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 8px; }

.settings-table {
  min-width: 0;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--s-control-radius);
}
.danger-zone { border-color: var(--negative-border); }
.save-status {
  align-self: center;
  color: var(--muted);
  font-size: 12px;
}
.save-error { color: var(--negative); }
</style>
