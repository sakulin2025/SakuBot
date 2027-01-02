export const apiRoot = '/api/v1/'
export const apiPath = (path: string) => apiRoot + path.replace(/^\//, '')

export function socketUrl(path: 'state/live' | 'chat/live' | 'conversation/ws') {
  const url = new URL(apiPath(path), location.href)
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.href
}
