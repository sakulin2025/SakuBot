import { shallowReactive, ref, onMounted, onUnmounted } from 'vue'
import { sessionToken, unauthorized } from './credentials'

export const consoleState = shallowReactive<Record<string, unknown>>(Object.create(null))
export const connected = ref(false)

function clear() {
  for (const key of Object.keys(consoleState)) delete consoleState[key]
}

export function useConsoleConnection() {
  let socket: WebSocket | undefined
  let retry: number | undefined
  let attempts = 0
  let previousToken = ''
  function stop(reset = true) {
    window.clearTimeout(retry)
    socket?.close()
    socket = undefined
    connected.value = false
    if (reset) clear()
  }
  function connect() {
    const token = sessionToken()
    stop(token !== previousToken)
    previousToken = token
    if (!token) return
    const url = new URL('/api/state/live', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = socket = new WebSocket(url)
    ws.onopen = () => { if (ws === socket) ws.send(JSON.stringify({ token })) }
    ws.onmessage = event => {
      if (ws !== socket) return
      const packet = JSON.parse(event.data)
      if (packet.type === 'snapshot') {
        clear()
        Object.assign(consoleState, packet.values)
        connected.value = true
        attempts = 0
      } else if (packet.type === 'set') consoleState[packet.key] = packet.value
      else if (packet.type === 'remove') delete consoleState[packet.key]
    }
    ws.onclose = event => {
      if (ws !== socket) return
      connected.value = false
      if (event.code === 4401) return unauthorized(token)
      retry = window.setTimeout(connect, Math.min(10000, 1000 * 2 ** attempts++))
    }
  }
  onMounted(() => {
    window.addEventListener('sakubot-token-changed', connect)
    connect()
  })
  onUnmounted(() => {
    window.removeEventListener('sakubot-token-changed', connect)
    stop()
  })
}
