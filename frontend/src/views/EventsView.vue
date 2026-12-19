<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { api, formatDate, parseJson } from '../api'
import { useConsole } from '../stores/console'
import type { EventRecord, MessageTailDecision, RequestMessageSource, RequestPrefixComparison, WakeDetail, WakeDetailMessage } from '../types'
import UiIcon from '../components/UiIcon.vue'
import UiBadge from '../components/UiBadge.vue'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
import StructuredValue from '../components/StructuredValue.vue'
import ModelRequestMessages from '../components/ModelRequestMessages.vue'
import RequestPrefixSummary from '../components/RequestPrefixSummary.vue'
defineProps<{ embedded?: boolean }>()
const store = useConsole()
const events = ref<EventRecord[]>([])
const busy = ref(false)
const query = ref('')
const filter = ref('')
const kind = ref('all')
const cursor = ref('')
const nextCursor = ref<string | null>(null)
const history = ref<string[]>([])
const creating = ref(false)
const submitting = ref(false)
const selected = ref<EventRecord | null>(null)
const selectedRun = ref<{ trace: string; status: string } | null>(null)
const simpleDetail = ref<WakeDetail | null>(null)
const detailMode = ref<'simple' | 'advanced'>('simple')
const detailBusy = ref(false)
const detailError = ref('')
const advancedBusy = ref(false)
const advancedError = ref('')
const requestView = ref<'visual' | 'json'>('visual')
const modelInputOpen = ref(false)
const openRequests = ref<Record<number, boolean>>({})
let listRequest: AbortController | undefined
let detailRequest: AbortController | undefined
let advancedRequest: AbortController | undefined
const messageProps = (items: WakeDetailMessage[] = []) => ({
  messages: items.map(item => item.message),
  sources: items.map(item => item.source),
  tails: items.map(item => item.tail),
  messagePositions: items.map(item => item.index),
})
const actualMessages = computed(() => messageProps(simpleDetail.value?.messages))
const temporaryMessages = computed(() => messageProps(simpleDetail.value?.injections))
const simpleRequestState = computed(() => simpleDetail.value?.request_state ?? (
  ['pending', 'running', 'waiting'].includes(selected.value?.status || '') ? 'not_submitted' : 'unavailable'
))
const asObject = (value: unknown): Record<string, unknown> => value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
const requestMessages = (body: unknown): unknown[] => Array.isArray(asObject(body).messages) ? asObject(body).messages as unknown[] : []
const requestTools = (body: unknown): unknown[] => Array.isArray(asObject(body).tools) ? asObject(body).tools as unknown[] : []
const otherFields = (body: unknown) => Object.fromEntries(Object.entries(asObject(body)).filter(([key]) => key !== 'messages' && key !== 'tools'))
const toolName = (value: unknown) => String(asObject(asObject(value).function).name || asObject(value).name || asObject(value).type || '工具')
type ModelRequest = { step: number; attempt?: number; body: unknown; prefix?: RequestPrefixComparison; message_sources?: RequestMessageSource[]; message_tails?: (MessageTailDecision | null)[] }
type RunTrace = { model_errors?: { step: number; error: string; details: unknown }[]; compressions?: { id: string; status: string; chunks: unknown[]; error?: string; summary?: string }[]; api_requests?: ModelRequest[]; temporary_contexts?: { step: number; messages: unknown[] }[]; result?: string; messages?: { role?: string; content?: unknown; tool_calls?: unknown[] }[] }
const trace = computed(() => parseJson(selectedRun.value?.trace) as RunTrace | undefined)
const injectionsByStep = computed(() => {
  const result = new Map<number, unknown[]>()
  for (const { step, messages } of trace.value?.temporary_contexts || []) {
    const batch = result.get(step) || []
    batch.push(...messages)
    result.set(step, batch)
  }
  return result
})
const requests = computed(() => {
  return Array.isArray(trace.value?.api_requests) ? trace.value.api_requests : []
})
const modelInput = computed(() => requests.value.find((request) => request.message_sources?.some(
  (source) => source.kind === 'wake' && source.event_id === selected.value?.id,
)) ?? requests.value[0])
const runResult = computed(() => {
  if (typeof trace.value?.result === 'string') return trace.value.result
  if (selectedRun.value?.status !== 'done' || !Array.isArray(trace.value?.messages)) return null
  const last = trace.value.messages.at(-1)
  return last?.role === 'assistant' && !last.tool_calls?.length && typeof last.content === 'string' ? last.content : null
})
const draft = reactive({ kind: 'wake', text: '', wake_details: '', send_result_to_source: true, include_context: false })
const visible = computed(() =>
  events.value.filter((event) => kind.value === 'all' || event.kind === kind.value),
)
async function load() {
  listRequest?.abort()
  const request = listRequest = new AbortController()
  busy.value = true
  try {
    const params = new URLSearchParams({
      limit: '30',
      query: query.value,
      status: filter.value,
    })
    if (cursor.value) params.set('before', cursor.value)
    if (kind.value !== 'wake') params.set('kind', kind.value === 'all' ? '' : kind.value)
    const result = await api<{ items: EventRecord[]; next_before: string | number | null }>((kind.value === 'wake' ? 'wake-log?' : 'events?') + params, { signal: request.signal })
    if (listRequest !== request) return
    events.value = result.items
    nextCursor.value = result.next_before == null ? null : String(result.next_before)
  } catch {
    if (!request.signal.aborted) store.toast('加载失败', true)
  } finally {
    if (listRequest === request) busy.value = false
  }
}
function search() {
  cursor.value = ''
  history.value = []
  load()
}
function selectKind(value: string) {
  kind.value = value
  search()
}
function create() {
  Object.assign(draft, {
    kind: 'wake',
    text: '',
    wake_details: '',
    send_result_to_source: true,
    include_context: false,
  })
  creating.value = true
}
async function submit() {
  submitting.value = true
  try {
    const { wake_details, ...event } = draft
    await api('events', { body: event.kind === 'wake' ? { ...event, wake_details } : event })
    creating.value = false
    search()
    store.toast('已创建')
  } catch {
    store.toast('创建失败', true)
  } finally {
    submitting.value = false
  }
}
async function cancel(event: EventRecord) {
  if (typeof event.id !== 'number') return
  try {
    const result = await api<{ cancelled: boolean }>('events/' + event.id + '/cancel', { body: {} })
    await load()
    store.toast(result.cancelled ? '已取消' : '状态已更新')
  } catch {
    store.toast('操作失败', true)
  }
}
function older() {
  if (nextCursor.value) {
    history.value.push(cursor.value)
    cursor.value = nextCursor.value
    load()
  }
}
function newer() {
  cursor.value = history.value.pop() || ''
  load()
}
function inspect(event: EventRecord) {
  closeDetail()
  selected.value = event
  void loadSimpleDetail()
}
async function loadSimpleDetail() {
  const event = selected.value
  if (event?.kind !== 'wake' || !event.run_id) return
  detailRequest?.abort()
  const request = detailRequest = new AbortController()
  detailError.value = ''
  detailBusy.value = true
  try {
    const params = new URLSearchParams()
    if (typeof event.id === 'number') params.set('event_id', String(event.id))
    const suffix = params.size ? '?' + params : ''
    const result = await api<WakeDetail>('runs/' + encodeURIComponent(event.run_id) + '/wake-detail' + suffix, { signal: request.signal })
    if (detailRequest === request && !request.signal.aborted) simpleDetail.value = result
  } catch {
    if (detailRequest === request && !request.signal.aborted) detailError.value = '加载详情失败'
  } finally {
    if (detailRequest === request) detailBusy.value = false
  }
}
async function showAdvancedDetail() {
  const event = selected.value
  if (event?.kind !== 'wake' || !event.run_id) return
  detailMode.value = 'advanced'
  if (selectedRun.value || advancedBusy.value) return
  const request = advancedRequest = new AbortController()
  advancedError.value = ''
  advancedBusy.value = true
  try {
    const result = await api<{ trace: string; status: string }>('runs/' + encodeURIComponent(event.run_id), { signal: request.signal })
    if (advancedRequest === request && !request.signal.aborted) {
      selectedRun.value = result
      if (requests.value.length) openRequests.value[requests.value.length - 1] = true
    }
  } catch {
    if (advancedRequest === request && !request.signal.aborted) advancedError.value = '加载高级详情失败'
  } finally {
    if (advancedRequest === request) advancedBusy.value = false
  }
}
function closeDetail() {
  detailRequest?.abort()
  advancedRequest?.abort()
  detailRequest = undefined
  advancedRequest = undefined
  selected.value = null
  selectedRun.value = null
  simpleDetail.value = null
  detailMode.value = 'simple'
  detailBusy.value = advancedBusy.value = false
  detailError.value = advancedError.value = ''
  requestView.value = 'visual'
  modelInputOpen.value = false
  openRequests.value = {}
}
onMounted(load)
onBeforeUnmount(() => {
  listRequest?.abort()
  closeDetail()
})
</script>
<template>
  <Teleport to="body"><div class="floating-actions">
    <SButton class="button primary" @click="create">
      <UiIcon name="plus" :size="17" />
      创建事件
    </SButton>
  </div></Teleport>
  <STabs :model-value="kind" variant="segmented" :items="[
    { value: 'all', label: '全部事件' },
    { value: 'wake', label: '唤醒 Agent' },
    { value: 'context', label: '上下文' },
    { value: 'notify', label: '直接通知' },
  ]" @update:model-value="selectKind" />
  <SCard class="surface">
    <form class="table-toolbar" @submit.prevent="search">
      <div class="search-field">
        <UiIcon name="search" :size="17" />
        <SInput v-model="query" aria-label="搜索事件" placeholder="搜索事件" />
      </div>
      <SSelect v-model="filter" aria-label="事件状态" class="filter-select" @change="search">
        <option value="">全部状态</option>
        <option value="pending">待处理</option>
        <option value="running">进行中</option>
        <option value="done">已完成</option>
        <option value="failed">失败</option>
        <option value="interrupted">已中断</option>
        <option value="recorded">已保存</option>
      </SSelect>
      <SButton class="icon-button" type="button" aria-label="刷新事件" :disabled="busy" @click="load">
        <UiIcon name="refresh" :class="{ spinning: busy }" :size="17" />
      </SButton>
      <span class="badge neutral">{{ store.pending }} 待处理</span>
    </form>
    <div v-if="busy && !events.length" class="loading-state">
      <UiIcon name="loading" class="spinning" :size="24" />
    </div>
    <div v-else-if="visible.length" class="event-list">
      <article v-for="event in visible" :key="event.id" class="event-card">
        <div class="event-marker">
          <UiIcon :name="event.kind === 'wake' ? 'events' : 'memory'" :size="18" />
        </div>
        <div class="event-content">
          <div class="event-head">
            <strong>{{ event.label || event.source }}</strong>
            <span v-if="event.actor" class="mono subtle">{{ event.actor }}</span>
            <UiBadge :status="event.kind" />
            <span class="event-date">{{ formatDate(event.at) }}</span>
          </div>
          <p class="event-text">{{ event.text.slice(0, 380) }}{{ event.text.length > 380 ? '…' : '' }}</p>
          <div class="event-footer">
            <span class="mono">#{{ event.id }}</span>
            <span>{{ event.target }}</span>
            <span v-if="event.kind === 'wake'" class="subtle">
              首个请求 · 临时注入 {{ event.injection_count ?? '—' }} · 工具 {{ event.tool_count ?? '—' }}
            </span>
            <div class="event-actions">
              <UiBadge :status="event.status" />
              <SButton
                v-if="event.status === 'pending' && typeof event.id === 'number'"
                class="text-button danger-text"
                @click="cancel(event)"
              >
                取消
              </SButton>
              <SButton class="text-button" @click="inspect(event)">
                详情
                <UiIcon name="right" :size="13" />
              </SButton>
            </div>
          </div>
        </div>
      </article>
    </div>
    <UiEmpty v-else />
    <div class="pagination">
      <span>{{ visible.length }} 条</span>
      <div>
        <SButton class="icon-button" aria-label="较新事件" :disabled="!history.length || busy" @click="newer">
          <UiIcon name="left" :size="17" />
        </SButton>
        <SButton
          class="icon-button"
          aria-label="较早事件"
          :disabled="!nextCursor || busy"
          @click="older"
        >
          <UiIcon name="right" :size="17" />
        </SButton>
      </div>
    </div>
  </SCard>
  <UiModal :open="creating" title="创建事件" @close="creating = false">
    <form id="event-form" class="form-stack" @submit.prevent="submit">
      <div class="field">
        <label for="event-kind">事件类型</label>
        <SSelect id="event-kind" v-model="draft.kind">
          <option value="wake">唤醒 Agent</option>
          <option value="context">上下文</option>
          <option value="notify">直接通知</option>
        </SSelect>
      </div>
      <div class="field">
        <label for="event-text">消息正文</label>
        <STextarea id="event-text" v-model="draft.text" rows="6" required></STextarea>
      </div>
      <div v-if="draft.kind === 'wake'" class="field">
        <label for="wake-details">附加资料</label>
        <STextarea id="wake-details" v-model="draft.wake_details" rows="3" maxlength="30000" />
      </div>
      <label v-if="draft.kind !== 'context'" class="checkbox-field">
        <SCheckbox v-model="draft.send_result_to_source" />发送到主对话源
      </label>
      <label v-if="draft.kind === 'notify'" class="checkbox-field">
        <SCheckbox v-model="draft.include_context" />
        加入上下文
      </label>
    </form>
    <template #footer>
      <SButton class="button" @click="creating = false">取消</SButton>
      <SButton form="event-form" class="button primary" :disabled="submitting">创建</SButton>
    </template>
  </UiModal>
  <UiModal :open="!!selected" :title="'事件 #' + (selected?.id || '')" wide @close="closeDetail">
    <div v-if="selected" class="detail-stack">
      <div class="detail-meta">
        <UiBadge :status="selected.kind" />
        <UiBadge :status="selectedRun?.status || simpleDetail?.status || selected.status" />
        <span class="mono">{{ selected.target }}</span>
        <SButton v-if="selected.kind === 'wake' && detailMode === 'simple'" class="button detail-actions" :disabled="!selected.run_id" @click="showAdvancedDetail">高级详情</SButton>
        <SButton v-else-if="selected.kind === 'wake'" class="button detail-actions" @click="detailMode = 'simple'">返回简易详情</SButton>
      </div>
      <template v-if="selected.kind === 'wake' && detailMode === 'simple'">
        <section class="request-section">
          <strong>消息</strong>
          <pre class="detail-text">{{ selected.text }}</pre>
        </section>
        <section class="request-section">
          <strong>实际消息<span v-if="simpleDetail?.step != null" class="subtle"> · 第 {{ simpleDetail.step }} 轮</span></strong>
          <div v-if="detailBusy">加载中</div>
          <div v-else-if="detailError" class="record-error">
            {{ detailError }}
            <SButton class="button" @click="loadSimpleDetail">重试</SButton>
          </div>
          <ModelRequestMessages v-else-if="simpleRequestState === 'recorded'" v-bind="actualMessages" send-order />
          <span v-else class="subtle">{{ simpleRequestState === 'not_submitted' ? '尚未提交模型' : '未记录实际消息' }}</span>
        </section>
        <section class="request-section">
          <strong>临时注入<span v-if="simpleRequestState === 'recorded'" class="subtle"> · {{ temporaryMessages.messages.length }}</span></strong>
          <div v-if="detailBusy">加载中</div>
          <span v-else-if="detailError" class="subtle">暂不可用</span>
          <ModelRequestMessages v-else-if="temporaryMessages.messages.length" v-bind="temporaryMessages" send-order />
          <span v-else class="subtle">{{ simpleRequestState === 'unavailable' ? '未记录临时注入' : '无' }}</span>
        </section>
      </template>
      <template v-else>
        <pre class="detail-text">{{ selected.text }}</pre>
        <details>
          <summary>元数据</summary>
          <pre class="json-block">{{ JSON.stringify(parseJson(selected.meta), null, 2) }}</pre>
        </details>
        <template v-if="selected.kind === 'wake'">
          <div v-if="advancedBusy">加载中</div>
          <div v-else-if="advancedError" class="record-error">
            {{ advancedError }}
            <SButton class="button" @click="showAdvancedDetail">重试</SButton>
          </div>
          <template v-else>
            <div v-if="runResult !== null">
              <strong>结果</strong>
              <pre class="detail-text">{{ runResult || '无文本结果' }}</pre>
            </div>
            <div v-if="!requests.length">暂无请求体</div>
          </template>
          <section v-for="(failure, index) in trace?.model_errors || []" :key="'failure:' + index" class="request-section">
            <strong>模型请求失败 · 第 {{ failure.step }} 轮</strong>
            <StructuredValue :value="failure.details" />
            <pre v-if="!failure.details" class="detail-text">{{ failure.error }}</pre>
          </section>
          <details v-for="compression in trace?.compressions || []" :key="compression.id" class="request-detail">
            <summary>上下文压缩 · {{ compression.status }}</summary>
            <StructuredValue :value="compression" />
          </details>
          <details v-if="modelInput" class="request-detail" @toggle="modelInputOpen = ($event.target as HTMLDetailsElement).open">
            <summary>本轮模型输入 · 第 {{ modelInput.step }} 轮 · {{ requestMessages(modelInput.body).length }} 条</summary>
            <div v-if="modelInputOpen" class="request-visual">
              <ModelRequestMessages :messages="requestMessages(modelInput.body)" :sources="modelInput.message_sources" :tails="modelInput.message_tails" send-order />
            </div>
          </details>
          <STabs v-if="requests.length" v-model="requestView" variant="segmented"
            :items="[{ value: 'visual', label: '可视化' }, { value: 'json', label: 'JSON' }]" />
          <details v-for="(request, index) in requests" :key="index" class="request-detail" :open="!!openRequests[index]" @toggle="openRequests[index] = ($event.target as HTMLDetailsElement).open">
            <summary>API 请求体 · 第 {{ request.step }} 轮{{ request.attempt ? ` · 重试 ${request.attempt}` : '' }}</summary>
            <pre v-if="openRequests[index] && requestView === 'json'" class="json-block">{{ JSON.stringify(request.body, null, 2) }}</pre>
            <div v-else-if="openRequests[index]" class="request-visual">
              <section v-if="request.prefix" class="request-section">
                <strong>请求前缀</strong>
                <RequestPrefixSummary :comparison="request.prefix" />
              </section>
              <section v-if="injectionsByStep.get(request.step)?.length" class="request-section">
                <strong>临时注入 · {{ injectionsByStep.get(request.step)?.length }}</strong>
                <article v-for="(item, itemIndex) in injectionsByStep.get(request.step)" :key="itemIndex" class="request-message">
                  <StructuredValue :value="item" />
                </article>
              </section>
              <section class="request-section">
                <strong>请求参数</strong>
                <StructuredValue :value="request.body && typeof request.body === 'object' && !Array.isArray(request.body) ? otherFields(request.body) : request.body" />
              </section>
              <section class="request-section">
                <strong>工具 · {{ requestTools(request.body).length }}</strong>
                <details v-for="(tool, toolIndex) in requestTools(request.body)" :key="toolIndex" class="request-item">
                  <summary>{{ toolName(tool) }}</summary>
                  <StructuredValue :value="tool" />
                </details>
                <span v-if="!requestTools(request.body).length" class="subtle">无工具</span>
              </section>
              <section class="request-section">
                <strong>消息 · {{ requestMessages(request.body).length }}</strong>
                <ModelRequestMessages :messages="requestMessages(request.body)" :sources="request.message_sources" :tails="request.message_tails" />
              </section>
            </div>
          </details>
        </template>
      </template>
      <div v-if="selected.error || simpleDetail?.error" class="record-error">{{ selected.error || simpleDetail?.error }}</div>
    </div>
  </UiModal>
</template>

<style scoped>
.detail-actions { margin-left: auto; }
.request-detail { border: 1px solid var(--border); border-radius: 12px; padding: 14px; }
.request-detail > summary, .request-item > summary { cursor: pointer; font-weight: 600; overflow-wrap: anywhere; }
.request-visual, .request-section { display: grid; gap: 12px; min-width: 0; }
.request-visual { padding-top: 16px; }
.request-section { padding: 14px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); }
.request-item { border: 1px solid var(--border); border-radius: 8px; padding: 10px; }
.request-item[open] > summary { margin-bottom: 12px; }
.request-message { min-width: 0; border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
</style>
