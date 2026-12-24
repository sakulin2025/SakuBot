<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowDown, MessageCircle, Sparkles } from '@lucide/vue'
import { useChatStore } from './store'
import { buildTimeline } from './timeline'
import type { Message, Pending, ProcessEntry } from './types'
import ChatHeader from './components/ChatHeader.vue'
import ChatComposer from './components/ChatComposer.vue'
import UserMessage from './components/UserMessage.vue'
import AssistantMessage from './components/AssistantMessage.vue'
import EventMessage from './components/EventMessage.vue'
import ToolGroup from './components/ToolGroup.vue'
import CompressionItem from './components/CompressionItem.vue'
import StreamingMessage from './components/StreamingMessage.vue'
import PendingMessage from './components/PendingMessage.vue'
import ChatDialog from './components/ChatDialog.vue'
import CopyButton from './components/CopyButton.vue'

const store = useChatStore()
const scroller = ref<HTMLElement>()
const follow = ref(true)
const retryMessage = ref<Message | null>(null)
const retryBusy = ref(false)
const retryError = ref('')
const rollbackMessage = ref<Message | null>(null)
const rollbackBusy = ref(false)
const rollbackError = ref('')
const selectedTool = ref<{ runId: string; key: string } | null>(null)
const flashError = ref('')
let flashTimer: ReturnType<typeof setTimeout> | undefined
let scrollFrame: number | undefined

const timeline = computed(() => buildTimeline(store.messages, store.processes))
const showStreaming = computed(() => !!store.running && !store.hasAssistantForRun)
const hasContent = computed(
  () => timeline.value.length > 0 || store.pending.length > 0 || showStreaming.value,
)
const mainMissing = computed(() => store.status?.enabled === true && store.mainAgent?.ready === false)
const composerError = computed(() => flashError.value || store.error || '')
const selectedEntry = computed<ProcessEntry | undefined>(() => {
  const selection = selectedTool.value
  if (!selection) return undefined
  return store.processes
    .find((run) => run.id === selection.runId)
    ?.entries.find((entry) => entry.key === selection.key)
})
const selectedToolLabel = computed(
  () => selectedEntry.value?.display?.label || selectedEntry.value?.name || '工具调用',
)

function pretty(value: unknown) {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function flash(message: string) {
  flashError.value = message
  clearTimeout(flashTimer)
  flashTimer = setTimeout(() => {
    flashError.value = ''
  }, 4000)
}

function queueScroll() {
  if (!follow.value || scrollFrame !== undefined) return
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = undefined
    const element = scroller.value
    if (element && follow.value) element.scrollTop = element.scrollHeight
  })
}

function jumpToBottom(smooth = false) {
  follow.value = true
  void nextTick(() => {
    const element = scroller.value
    if (!element) return
    element.scrollTo({ top: element.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  })
}

function onScroll() {
  const element = scroller.value
  if (!element) return
  follow.value = element.scrollHeight - element.scrollTop - element.clientHeight < 120
}

async function loadOlder() {
  const element = scroller.value
  if (!element || store.olderBusy) return
  const previousHeight = element.scrollHeight
  const previousTop = element.scrollTop
  follow.value = false
  await store.loadOlder()
  await nextTick()
  if (element) element.scrollTop = previousTop + element.scrollHeight - previousHeight
}

async function onSend(text: string) {
  jumpToBottom()
  await store.send(text)
  jumpToBottom()
}

async function onStop() {
  try {
    await store.stopRun()
  } catch (exc) {
    flash(exc instanceof Error ? exc.message : '停止失败')
  }
}

function messageById(id: number) {
  return store.messages.find((item) => item.id === id) || null
}

function askRetry(id: number) {
  retryError.value = ''
  retryMessage.value = messageById(id)
}

async function confirmRetry() {
  if (!retryMessage.value || retryBusy.value) return
  retryBusy.value = true
  retryError.value = ''
  try {
    await store.retryWake(retryMessage.value.id)
    retryMessage.value = null
  } catch (exc) {
    retryError.value = exc instanceof Error ? exc.message : '重试失败'
  } finally {
    retryBusy.value = false
  }
}

function askRollback(id: number) {
  rollbackError.value = ''
  rollbackMessage.value = messageById(id)
}

async function confirmRollback() {
  if (!rollbackMessage.value || rollbackBusy.value) return
  rollbackBusy.value = true
  rollbackError.value = ''
  try {
    await store.rollback(rollbackMessage.value.id)
    rollbackMessage.value = null
    jumpToBottom()
  } catch (exc) {
    rollbackError.value = exc instanceof Error ? exc.message : '回退失败'
  } finally {
    rollbackBusy.value = false
  }
}

function openTool(runId: string, entry: ProcessEntry) {
  selectedTool.value = { runId, key: entry.key }
}

async function retryPending(item: Pending) {
  await store.retry(item)
}

watch(
  () => store.tick,
  () => queueScroll(),
)

onMounted(() => {
  jumpToBottom()
})
onUnmounted(() => {
  clearTimeout(flashTimer)
  if (scrollFrame !== undefined) cancelAnimationFrame(scrollFrame)
})
</script>

<template>
  <div class="chat-app">
    <ChatHeader />

    <main ref="scroller" class="chat-viewport" @scroll.passive="onScroll">
      <div class="chat-column">
        <div v-if="store.hasMore" class="history-row">
          <button type="button" class="history-button" :disabled="store.olderBusy" @click="loadOlder">
            {{ store.olderBusy ? '加载中…' : '加载更早消息' }}
          </button>
        </div>

        <template v-for="item in timeline" :key="item.key">
          <template v-if="item.kind === 'message'">
            <EventMessage
              v-if="item.message.role === 'event'"
              :message="item.message"
              :running="!!store.running"
              :disabled="store.status?.enabled === false"
              @retry="askRetry"
              @rollback="askRollback"
            />
            <UserMessage
              v-else-if="item.message.role === 'user'"
              :message="item.message"
              :running="!!store.running"
              :disabled="store.status?.enabled === false"
              @retry="askRetry"
              @rollback="askRollback"
            />
            <AssistantMessage v-else :message="item.message" />
          </template>
          <ToolGroup
            v-else-if="item.kind === 'tools'"
            :entries="item.entries"
            :run-id="item.runId"
            @select="openTool"
          />
          <CompressionItem v-else :entry="item.entry" />
        </template>

        <StreamingMessage v-if="showStreaming" :step="store.activeStep" :persona="store.running" />
        <PendingMessage v-for="item in store.pending" :key="item.id" :item="item" @retry="retryPending" />

        <section v-if="!hasContent" class="chat-empty">
          <span class="empty-icon"><Sparkles :size="24" /></span>
          <h1>开始一段对话</h1>
          <p>这里是主 Agent 的单会话空间，网页与外部会话源共用同一份上下文。</p>
          <div class="empty-tips">
            <span><MessageCircle :size="14" /> 支持 Markdown 与代码高亮</span>
            <span>Enter 发送 · Shift + Enter 换行</span>
            <span>外部回复跟随当前会话源</span>
          </div>
        </section>
      </div>
    </main>

    <div class="composer-dock">
      <button
        v-if="!follow"
        type="button"
        class="scroll-bottom"
        title="回到底部"
        aria-label="回到底部"
        @click="jumpToBottom(true)"
      >
        <ArrowDown :size="16" />
        <span>回到底部</span>
      </button>
      <ChatComposer
        :disabled="!store.canSend"
        :inactive="store.status ? !store.status.enabled : false"
        :model-missing="mainMissing"
        :running="!!store.running"
        :stopping="store.stopping"
        :error="composerError"
        :queue-count="store.queuedCount"
        @send="onSend"
        @stop="onStop"
      />
    </div>

    <ChatDialog
      :open="!!retryMessage"
      title="重试失败的请求"
      @close="!retryBusy && (retryMessage = null)"
    >
      <p v-if="retryError" class="dialog-error">{{ retryError }}</p>
      <p class="dialog-copy">将使用原消息重新触发主 Agent，不会新增一条重复消息。</p>
      <template #footer>
        <button type="button" class="button ghost" :disabled="retryBusy" @click="retryMessage = null">取消</button>
        <button type="button" class="button primary" :disabled="retryBusy" @click="confirmRetry">
          {{ retryBusy ? '重试中…' : '确认重试' }}
        </button>
      </template>
    </ChatDialog>

    <ChatDialog
      :open="!!rollbackMessage"
      title="确认回退主对话"
      @close="!rollbackBusy && (rollbackMessage = null)"
    >
      <p class="dialog-copy">将此消息及之后的内容移出主上下文和聊天窗口，运行日志保留。已执行的工具操作不会撤销。</p>
      <pre v-if="rollbackMessage" class="dialog-quote">{{ rollbackMessage.text }}</pre>
      <p v-if="rollbackError" class="dialog-error">{{ rollbackError }}</p>
      <template #footer>
        <button type="button" class="button ghost" :disabled="rollbackBusy" @click="rollbackMessage = null">取消</button>
        <button type="button" class="button primary" :disabled="rollbackBusy" @click="confirmRollback">
          {{ rollbackBusy ? '回退中…' : '确认回退' }}
        </button>
      </template>
    </ChatDialog>

    <ChatDialog
      :open="!!selectedTool"
      :title="selectedToolLabel"
      wide
      description="工具调用详情"
      @close="selectedTool = null"
    >
      <div v-if="selectedEntry" class="tool-detail">
        <div class="tool-detail-head">
          <span class="tool-detail-status" :class="'is-' + selectedEntry.status">
            {{
              selectedEntry.status === 'running' || selectedEntry.status === 'waiting'
                ? '执行中'
                : selectedEntry.status === 'failed'
                  ? '执行失败'
                  : selectedEntry.status === 'interrupted'
                    ? '已中断'
                    : '已完成'
            }}
          </span>
          <code v-if="selectedEntry.name">{{ selectedEntry.name }}</code>
        </div>
        <section v-if="selectedEntry.arguments !== undefined">
          <div class="tool-detail-label">
            <strong>参数</strong>
            <CopyButton :text="pretty(selectedEntry.arguments)" title="复制参数" />
          </div>
          <pre>{{ pretty(selectedEntry.arguments) }}</pre>
        </section>
        <section v-if="selectedEntry.output !== undefined && selectedEntry.output !== ''">
          <div class="tool-detail-label">
            <strong>结果</strong>
            <CopyButton :text="pretty(selectedEntry.output)" title="复制结果" />
          </div>
          <pre>{{ pretty(selectedEntry.output) }}</pre>
        </section>
        <p v-if="selectedEntry.error" class="dialog-error">{{ selectedEntry.error }}</p>
      </div>
    </ChatDialog>
  </div>
</template>
