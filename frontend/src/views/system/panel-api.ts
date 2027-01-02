import { useRouter } from 'vue-router'
import { api, transfer } from '../../api'
import { useConsole } from '../../stores/console'

export function useSystemPanel(owner: string) {
  const router = useRouter()
  const store = useConsole()
  const endpoint = (path: string) => 'system/' + owner + '/' + path.replace(/^\//, '')

  async function fileRequest(path: string, file?: File) {
    return transfer(endpoint(path), file
      ? { method: 'PUT', headers: { 'Content-Type': 'application/octet-stream' }, body: file }
      : {})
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
