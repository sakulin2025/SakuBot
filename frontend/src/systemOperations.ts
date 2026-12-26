import { api } from './api'
import type { SystemOperation } from './types'

export async function waitOperation(identifier: string, signal?: AbortSignal) {
  const deadline = Date.now() + 600000
  while (Date.now() < deadline) {
    signal?.throwIfAborted()
    const operation = await api<SystemOperation>('system-operations/' + identifier, { timeout: 15000, signal })
    if (operation.status === 'done') return operation
    if (['failed', 'interrupted', 'cancelled'].includes(operation.status)) {
      throw new Error(operation.error || '操作未完成')
    }
    await new Promise((resolve) => setTimeout(resolve, 800))
  }
  throw new Error('操作仍在执行，请稍后刷新')
}
