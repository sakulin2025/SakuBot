import { useRouter } from 'vue-router'
import { api, ApiError } from '../../api'
import { sessionToken, unauthorized } from '../../credentials'
import { useConsole } from '../../stores/console'

export function useSystemPanel(owner: string) {
  const router = useRouter()
  const store = useConsole()
  const endpoint = (path: string) => 'system/' + owner + '/' + path.replace(/^\//, '')

  async function fileRequest(path: string, file?: File) {
    const token = sessionToken()
    const headers = new Headers({ Authorization: 'Bearer ' + token })
    if (file) headers.set('Content-Type', 'application/octet-stream')
    const response = await fetch('/api/' + endpoint(path), {
      method: file ? 'PUT' : 'GET',
      headers,
      body: file,
    })
    if (response.status === 401) unauthorized(token)
    if (!response.ok) {
      const data = await response.json().catch(() => ({}))
      throw new ApiError(response.status, typeof data.detail === 'string' ? data.detail : undefined)
    }
    return response
  }

  return {
    api: <T>(path: string, body?: unknown, method?: string) => api<T>(endpoint(path), { body, method }),
    coreApi: <T>(path: string, body?: unknown, method?: string) =>
      api<T>(path.replace(/^\//, ''), { body, method }),
    upload: async <T>(path: string, file: File): Promise<T> => (await fileRequest(path, file)).json(),
    download: async (path: string, name: string) => {
      const response = await fileRequest(path)
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = name
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 30000)
    },
    toast: (text: string, error = false) => store.toast(text, error),
    navigate: (path: string) => router.push(path),
    refresh: () => store.refresh(),
  }
}
