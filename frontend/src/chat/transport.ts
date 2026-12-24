import { sessionToken } from '../credentials'
import type { LivePacket, SocketState } from './types'

export interface ChatTransportHandlers {
  onPacket: (packet: LivePacket) => void
  onState: (state: SocketState) => void
  onUnauthorized: (token: string) => void
}

export interface ChatTransport {
  connect: () => void
  close: () => void
  reconnect: () => void
  send: (payload: unknown) => boolean
}

export function createChatTransport(handlers: ChatTransportHandlers): ChatTransport {
  let socket: WebSocket | undefined
  let reconnectTimer: ReturnType<typeof setTimeout> | undefined
  let attempt = 0
  let disposed = false
  let token = ''

  function clearReconnect() {
    if (reconnectTimer !== undefined) {
      clearTimeout(reconnectTimer)
      reconnectTimer = undefined
    }
  }

  function scheduleReconnect() {
    if (disposed) return
    clearReconnect()
    const delay = Math.min(10000, 1000 * 2 ** Math.min(attempt++, 4))
    reconnectTimer = setTimeout(connect, delay)
  }

  function connect() {
    disposed = false
    clearReconnect()
    token = sessionToken()
    if (!token) {
      handlers.onState('offline')
      return
    }
    handlers.onState('connecting')
    const url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/chat/live'
    const current = new WebSocket(url)
    socket = current
    current.onopen = () => {
      if (socket !== current) return
      current.send(JSON.stringify({ token }))
    }
    current.onmessage = (event) => {
      if (socket !== current) return
      try {
        const packet = JSON.parse(event.data) as LivePacket
        if (packet && typeof packet.type === 'string') handlers.onPacket(packet)
      } catch {
        /* Ignore malformed live packets; the next snapshot/refresh recovers state. */
      }
    }
    current.onclose = (event) => {
      if (socket !== current) return
      socket = undefined
      handlers.onState('offline')
      if (disposed) return
      if (event.code === 4401 && token === sessionToken()) {
        handlers.onUnauthorized(token)
        scheduleReconnect()
        return
      }
      scheduleReconnect()
    }
    current.onerror = () => {
      if (socket === current) current.close()
    }
  }

  function close() {
    disposed = true
    clearReconnect()
    const current = socket
    socket = undefined
    if (current) {
      current.onopen = null
      current.onmessage = null
      current.onclose = null
      current.onerror = null
      current.close()
    }
    handlers.onState('offline')
  }

  function reconnect() {
    close()
    attempt = 0
    disposed = false
    connect()
  }

  function send(payload: unknown) {
    if (!socket || socket.readyState !== WebSocket.OPEN) return false
    try {
      socket.send(JSON.stringify(payload))
      return true
    } catch {
      return false
    }
  }

  return { connect, close, reconnect, send }
}
