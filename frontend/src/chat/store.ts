import { computed, ref, watch } from 'vue'
import { setSystemZone } from '../timezone'
import { defineStore } from 'pinia'
import { request as callApi } from '../client'
import { ApiError } from '../api'
import { clearToken, rememberedToken, rememberToken, sessionToken, setSessionToken } from '../credentials'
import { createChatTransport, type ChatTransport } from './transport'
import type {
  AgentSummary,
  ChatStatus,
  LivePacket,
  Message,
  ModelStep,
  Pending,
  ProcessEntry,
  ProcessRun,
  RunningRun,
  Snapshot,
  SocketState,
} from './types'

export const useChatStore = defineStore('chat', () => {
  const ready = ref(false)
  const authenticated = ref(false)
  const authError = ref('')
  const loading = ref(false)
  const olderBusy = ref(false)
  const stopping = ref(false)
  const error = ref('')
  const socketState = ref<SocketState>('offline')
  const tick = ref(0)

  const messages = ref<Message[]>([])
  const steps = ref<ModelStep[]>([])
  const pending = ref<Pending[]>([])
  const processes = ref<ProcessRun[]>([])
  const before = ref<number | null>(null)
  const hasMore = ref(false)
  const running = ref<RunningRun | null>(null)

  const status = ref<ChatStatus | null>(null)
  watch(() => status.value?.timezone, setSystemZone, { flush: 'sync' })
  const mainAgent = ref<AgentSummary | null>(null)

  const canSend = computed(
    () => authenticated.value && !!status.value?.enabled && mainAgent.value?.ready === true,
  )
  const contextUsage = computed(() => status.value?.main_context_usage ?? null)
  const queuedCount = computed(
    () => status.value?.queue.filter((item) => item.status === 'pending').reduce((sum, item) => sum + item.count, 0) || 0,
  )
  const activeStep = computed(() =>
    steps.value.filter((step) => step.run_id === running.value?.id && step.content).at(-1),
  )
  const hasAssistantForRun = computed(() =>
    messages.value.some((message) => message.role === 'assistant' && message.meta.run_id === running.value?.id),
  )

  let transport: ChatTransport | undefined
  let sequence = 0
  let contextRevision = -1
  let contextCutoff = 0
  let pollTimer: ReturnType<typeof setInterval> | undefined
  let pollCount = 0
  let deltaBuffer = new Map<string, string>()
  let deltaFrame: number | undefined

  function resetChatState() {
    messages.value = []
    steps.value = []
    pending.value = []
    processes.value = []
    before.value = null
    hasMore.value = false
    running.value = null
    error.value = ''
    sequence = 0
    contextRevision = -1
    contextCutoff = 0
    cancelDeltas()
    tick.value++
  }

  function cancelDeltas() {
    if (deltaFrame !== undefined) {
      cancelAnimationFrame(deltaFrame)
      deltaFrame = undefined
    }
    deltaBuffer = new Map()
  }

  function flushDeltas() {
    if (deltaFrame !== undefined) {
      cancelAnimationFrame(deltaFrame)
      deltaFrame = undefined
    }
    if (!deltaBuffer.size) return
    const entries = [...deltaBuffer]
    deltaBuffer = new Map()
    for (const [requestId, text] of entries) {
      let step = steps.value.find((item) => item.request_id === requestId)
      if (!step) {
        step = {
          request_id: requestId,
          run_id: running.value?.id || '',
          step: 1,
          content: '',
          status: 'running',
        }
        steps.value.push(step)
      }
      step.content = (step.content + text).slice(-200000)
    }
    tick.value++
  }

  function scheduleDelta(requestId: string, text: string) {
    deltaBuffer.set(requestId, (deltaBuffer.get(requestId) || '') + text)
    if (deltaFrame !== undefined) return
    deltaFrame = requestAnimationFrame(() => {
      deltaFrame = undefined
      flushDeltas()
    })
  }

  function clearPage(revision: number, cutoff: number) {
    if (revision <= contextRevision) return
    contextRevision = revision
    contextCutoff = cutoff
    messages.value = []
    steps.value = []
    pending.value = []
    processes.value = []
    running.value = null
    before.value = null
    hasMore.value = false
    error.value = ''
    cancelDeltas()
    tick.value++
  }

  function dropConfirmedPending() {
    const confirmed = new Set(
      messages.value
        .map((row) => row.client_id)
        .filter((value): value is string => typeof value === 'string' && value !== ''),
    )
    if (!confirmed.size) return
    pending.value = pending.value.filter((item) => !confirmed.has(item.id))
  }

  function merge(row: Message) {
    if (row.id <= contextCutoff) return
    const index = messages.value.findIndex((item) => item.id === row.id)
    if (index < 0) messages.value.push(row)
    else messages.value[index] = row
    messages.value.sort((a, b) => a.id - b.id)
    dropConfirmedPending()
    tick.value++
  }

  function snapshot(data: Snapshot, replace = true, authoritative = false) {
    if (data.context_revision < contextRevision) return
    clearPage(data.context_revision, data.context_cutoff)
    if (replace) {
      const stale = !authoritative && data.sequence < sequence
      const combined = new Map<number, Message>()
      for (const row of stale ? [...data.messages, ...messages.value] : [...messages.value, ...data.messages]) {
        combined.set(row.id, row)
      }
      messages.value = [...combined.values()].filter((row) => row.id > contextCutoff)
      if (!stale) {
        cancelDeltas()
        steps.value = data.live || []
        running.value = data.running
      }
    } else {
      for (const row of data.messages) {
        if (!messages.value.some((item) => item.id === row.id)) messages.value.push(row)
      }
    }
    messages.value.sort((a, b) => a.id - b.id)
    dropConfirmedPending()
    if (!replace || authoritative || data.sequence >= sequence) {
      for (const run of data.processes || []) {
        const index = processes.value.findIndex((item) => item.id === run.id)
        if (index < 0) processes.value.push(run)
        else processes.value[index] = run
      }
    }
    if (!replace || before.value === null) {
      before.value = data.before
      hasMore.value = data.has_more
    }
    sequence = authoritative ? data.sequence : Math.max(sequence, data.sequence)
    tick.value++
  }

  function processEntry(runId: string, entry: ProcessEntry) {
    const run = processes.value.find((item) => item.id === runId)
    if (!run) return
    const index = run.entries.findIndex((item) => item.key === entry.key)
    if (index < 0) run.entries.push(entry)
    else run.entries[index] = { ...run.entries[index], ...entry }
    run.entries.sort((a, b) => a.at - b.at)
    tick.value++
  }

  function runDone(id: string, runState: string, message?: string) {
    flushDeltas()
    const eventId = running.value?.id === id ? running.value.event_id : null
    if (eventId) {
      const row = messages.value.find((item) => item.id === eventId)
      if (row) row.status = runState
    }
    if (running.value?.id === id) running.value = null
    const process = processes.value.find((item) => item.id === id)
    if (process) process.status = runState
    for (const step of steps.value.filter((item) => item.run_id === id)) step.status = runState
    if (message) error.value = message
    tick.value++
  }

  function receive(packet: LivePacket) {
    if (packet.type === 'snapshot') {
      snapshot(packet as unknown as Snapshot, true, true)
      socketState.value = 'online'
      return
    }
    if (packet.type === 'resync') {
      void refresh().catch(() => {})
      return
    }
    if (packet.type === 'ping') return
    if (packet.sequence && packet.sequence <= sequence) return
    if (packet.sequence) sequence = packet.sequence

    if (packet.type === 'context.cleared') {
      clearPage(packet.revision, packet.cutoff)
    } else if (packet.type === 'persona.avatar') {
      for (const message of messages.value) {
        if (message.persona_id === packet.persona_id) message.persona_avatar = packet.persona_avatar
      }
      if (running.value && running.value.persona_id === packet.persona_id) {
        running.value.persona_avatar = packet.persona_avatar
      }
    } else if (packet.type === 'message' || packet.type === 'ack') {
      merge(packet.message)
    } else if (packet.type === 'send.error') {
      const item = pending.value.find((entry) => entry.id === packet.client_id)
      if (item) {
        item.status = 'failed'
        item.error = packet.error || '发送失败'
        tick.value++
      }
    } else if (packet.type === 'run.started') {
      const previous = running.value?.id === packet.run_id ? running.value : undefined
      const persona = (key: 'persona_id' | 'persona_name' | 'persona_avatar') =>
        typeof packet[key] === 'string' && packet[key] ? packet[key] : previous?.[key]
      running.value = {
        id: packet.run_id,
        event_id: packet.event_id,
        started: packet.at,
        persona_id: persona('persona_id'),
        persona_name: persona('persona_name'),
        persona_avatar: persona('persona_avatar'),
      }
      if (!processes.value.some((item) => item.id === packet.run_id)) {
        processes.value.push({ id: packet.run_id, event_id: packet.event_id, status: 'running', entries: [] })
      }
      cancelDeltas()
      steps.value = []
      const row = messages.value.find((item) => item.id === packet.event_id)
      if (row) row.status = 'running'
      tick.value++
    } else if (packet.type === 'run.completed' || packet.type === 'run.failed') {
      runDone(packet.run_id, packet.type === 'run.completed' ? 'done' : 'failed', packet.error)
    } else if (packet.type === 'model.started') {
      processEntry(packet.run_id, {
        key: 'model:' + packet.step,
        kind: 'model',
        at: packet.at,
        step: packet.step,
        status: 'running',
      })
      steps.value = steps.value.filter((step) => step.request_id !== packet.request_id)
      steps.value.push({
        request_id: packet.request_id,
        run_id: packet.run_id,
        step: packet.step,
        content: '',
        status: 'running',
      })
      tick.value++
    } else if (packet.type === 'model.delta') {
      scheduleDelta(packet.request_id, packet.text || '')
    } else if (packet.type === 'model.completed' || packet.type === 'model.failed') {
      flushDeltas()
      const step = steps.value.find((item) => item.request_id === packet.request_id)
      if (step) {
        step.status = packet.type === 'model.completed' ? 'done' : 'failed'
        const entry = processes.value
          .find((item) => item.id === packet.run_id)
          ?.entries.find((item) => item.key === 'model:' + step.step)
        if (entry) entry.status = step.status
      }
      tick.value++
    } else if (packet.type === 'compression.started') {
      processEntry(packet.run_id, {
        key: 'compression:' + packet.compression_id,
        kind: 'compression',
        at: packet.at,
        status: 'running',
      })
    } else if (packet.type === 'compression.completed' || packet.type === 'compression.failed') {
      const entry = processes.value
        .find((item) => item.id === packet.run_id)
        ?.entries.find((item) => item.key === 'compression:' + packet.compression_id)
      if (entry) {
        entry.status = packet.type === 'compression.completed' ? 'done' : 'failed'
        entry.finished = packet.at
        entry.error = packet.error
        tick.value++
      }
    } else if (packet.type === 'tool.started') {
      processEntry(packet.run_id, {
        key: 'tool:' + packet.call_id,
        kind: 'tool',
        at: packet.at,
        name: packet.name,
        plugin_id: packet.plugin_id,
        status: 'running',
        arguments: packet.arguments,
        display: packet.display,
      })
    } else if (packet.type === 'tool.resolved') {
      const entry = processes.value
        .find((item) => item.id === packet.run_id)
        ?.entries.find((item) => item.key === 'tool:' + packet.call_id)
      if (entry && packet.display) {
        entry.display = packet.display
        tick.value++
      }
    } else if (packet.type === 'tool.completed' || packet.type === 'tool.failed') {
      const entry = processes.value
        .find((item) => item.id === packet.run_id)
        ?.entries.find((item) => item.key === 'tool:' + packet.call_id)
      if (entry) {
        entry.status = packet.type === 'tool.completed' ? 'done' : 'failed'
        entry.finished = packet.at
        entry.output = packet.output
        entry.error = packet.error
        tick.value++
      }
    } else if (packet.type === 'plugin.state') {
      tick.value++
    }
  }

  async function refresh() {
    loading.value = true
    try {
      const data = await callApi('get', '/api/v1/chat')
      snapshot(data)
      error.value = ''
    } catch (exc) {
      error.value = exc instanceof Error ? exc.message : '加载失败'
      throw exc
    } finally {
      loading.value = false
    }
  }

  async function loadOlder() {
    if (!before.value || olderBusy.value) return
    olderBusy.value = true
    try {
      const data = await callApi('get', '/api/v1/chat', { query: { before: before.value } })
      snapshot(data, false)
      error.value = ''
    } catch (exc) {
      error.value = exc instanceof Error ? exc.message : '加载失败'
    } finally {
      olderBusy.value = false
    }
  }

  async function refreshStatus(forceAgents = false) {
    const data = await callApi('get', '/api/v1/status')
    const agentsChanged = !status.value || status.value.agents_revision !== data.agents_revision
    status.value = data
    if (agentsChanged || forceAgents) {
      const agents = await callApi('get', '/api/v1/agents')
      mainAgent.value = agents.items.find((item) => item.id === 'main') || null
    }
  }

  async function refreshMeta() {
    const [statusData, agents] = await Promise.all([
      callApi('get', '/api/v1/status'),
      callApi('get', '/api/v1/agents'),
    ])
    status.value = statusData
    mainAgent.value = agents.items.find((item) => item.id === 'main') || null
  }

  async function pollTick() {
    if (!authenticated.value || document.hidden) return
    for (const item of pending.value) {
      if (item.status === 'sending' && item.sent_at && Date.now() - item.sent_at > 30000) {
        item.status = 'failed'
        item.error = '未确认发送'
        tick.value++
      }
    }
    try {
      if (socketState.value !== 'online') await refresh()
      pollCount++
      await refreshStatus(pollCount % 3 === 0)
    } catch {
      /* Retry on the next poll tick. */
    }
  }

  function startPolling() {
    stopPolling()
    pollCount = 0
    pollTimer = setInterval(() => {
      void pollTick()
    }, 5000)
  }

  function stopPolling() {
    if (pollTimer !== undefined) {
      clearInterval(pollTimer)
      pollTimer = undefined
    }
  }

  function connectSocket() {
    transport?.close()
    transport = createChatTransport({
      onPacket: receive,
      onState: (state) => {
        socketState.value = state
      },
      onUnauthorized: (token) => {
        if (token === sessionToken()) logout(false)
      },
    })
    transport.connect()
  }

  async function initialize() {
    const saved = sessionToken() || rememberedToken()
    if (saved) {
      if (!sessionToken()) setSessionToken(saved)
      try {
        await refreshMeta()
        await refresh()
        authenticated.value = true
        rememberToken(saved)
        connectSocket()
        startPolling()
      } catch {
        clearToken(false)
        authenticated.value = false
      }
    }
    ready.value = true
  }

  async function login(token: string) {
    token = token.trim()
    if (!token) throw new Error('请输入管理令牌')
    authError.value = ''
    setSessionToken(token)
    try {
      await refreshMeta()
      await refresh()
      authenticated.value = true
      rememberToken(token)
      connectSocket()
      startPolling()
    } catch (exc) {
      clearToken(false)
      authenticated.value = false
      throw exc
    }
  }

  function logout(forget = true) {
    stopPolling()
    transport?.close()
    transport = undefined
    clearToken(forget)
    authenticated.value = false
    authError.value = ''
    socketState.value = 'offline'
    status.value = null
    mainAgent.value = null
    resetChatState()
  }

  function expireSession() {
    if (authenticated.value) logout(false)
  }

  async function dispatch(item: Pending) {
    item.status = 'sending'
    item.error = ''
    item.sent_at = Date.now()
    tick.value++
    const sent = transport?.send({ type: 'send', text: item.text, client_id: item.id })
    if (!sent) {
      try {
        const result = await callApi('post', '/api/v1/chat', {
          body: { text: item.text, client_id: item.id },
        })
        merge(result.message)
      } catch (exc) {
        item.status = 'failed'
        item.error = exc instanceof ApiError && [400, 422].includes(exc.status) ? '发送失败' : '连接失败'
        tick.value++
      }
    }
  }

  async function send(text: string) {
    if (!canSend.value || !text.trim()) return
    const item: Pending = {
      id:
        crypto.randomUUID?.() ??
        Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) => value.toString(16).padStart(2, '0')).join(''),
      text,
      status: 'sending',
    }
    pending.value.push(item)
    tick.value++
    await dispatch(item)
  }

  async function retry(item: Pending) {
    await dispatch(item)
  }

  async function retryWake(eventId: number) {
    const result = await callApi('post', '/api/v1/chat/retry', { body: { event_id: eventId } })
    merge(result.message)
    return result
  }

  async function rollback(eventId: number) {
    if (running.value) throw new Error('运行中无法回退主对话')
    const data = await callApi('post', '/api/v1/chat/rollback', {
      body: { event_id: eventId, revision: contextRevision, confirmation: '回退' },
    })
    snapshot(data, true, true)
    return data
  }

  async function stopRun() {
    const runId = running.value?.id
    if (!runId || stopping.value) return
    stopping.value = true
    try {
      await callApi('post', '/api/v1/chat/stop', { body: { run_id: runId } })
      await refresh()
    } finally {
      stopping.value = false
    }
  }

  function setAuthError(message: string) {
    authError.value = message
  }

  watch(
    () => authenticated.value,
    (value) => {
      if (!value) stopPolling()
    },
  )

  return {
    ready,
    authenticated,
    authError,
    loading,
    olderBusy,
    stopping,
    error,
    socketState,
    tick,
    messages,
    steps,
    pending,
    processes,
    before,
    hasMore,
    running,
    status,
    mainAgent,
    canSend,
    contextUsage,
    queuedCount,
    activeStep,
    hasAssistantForRun,
    initialize,
    login,
    logout,
    expireSession,
    refresh,
    loadOlder,
    refreshStatus,
    refreshMeta,
    receive,
    send,
    dispatch,
    retry,
    retryWake,
    rollback,
    stopRun,
    setAuthError,
  }
})
