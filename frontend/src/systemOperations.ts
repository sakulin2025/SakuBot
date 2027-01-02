import { computed, watch } from 'vue'
import { api } from './api'
import { consoleState, connected } from './consoleState'
import type { SystemOperation } from './types'

export interface SystemTask {
  retryable?: boolean
  seq: number
  id: string
  action: string
  title: string
  status: string
  requester: string
  updated: number
  created: number
  progress: number | null
  stage: string
  error: string
}
export const activeTasks = computed(() => (consoleState.systemTasks as SystemTask[] | undefined) ?? [])

export async function waitOperation(identifier: string, signal?: AbortSignal) {
  const running = computed(() => activeTasks.value.some(task => task.id === identifier))
  for (;;) {
    signal?.throwIfAborted()
    if (!connected.value || !running.value) {
      const operation = await api<SystemOperation>('system-operations/' + identifier, { timeout: 15000, signal })
      if (operation.status === 'done') return operation
      if (['failed', 'interrupted', 'cancelled'].includes(operation.status)) {
        throw new Error(operation.error || '操作未完成')
      }
    }
    signal?.throwIfAborted()
    await new Promise<void>(resolve => {
      const stop = watch([running, connected, () => consoleState.systemTaskHistory], finish)
      const timer = window.setTimeout(finish, connected.value && running.value ? 60000 : 3000)
      signal?.addEventListener('abort', finish, { once: true })
      function finish() {
        stop()
        window.clearTimeout(timer)
        signal?.removeEventListener('abort', finish)
        resolve()
      }
    })
  }
}

export const labels: Record<string, string> = {
  'plugin.marketplace_install': '市场安装',
  'plugin.dev_enable': '开启开发状态', 'plugin.dev_bind': '绑定源码目录',
  'plugin.dev_unbind': '解除源码绑定', 'plugin.dev_apply': '编译应用',
  'plugin.dev_exit': '退出开发状态', 'plugin.convert_marketplace': '转换为市场插件',
  'plugin.marketplace_update': '市场更新', 'system.restart': '重启系统', 'system.update': '增量更新',
  'plugin.toggle': '切换插件状态', 'plugin.reload': '重载插件', 'plugin.delete': '删除插件',
  'plugin.create': '从源码创建插件', 'plugin.import': '导入插件', 'plugin.export': '导出插件', 'config.patch': '更新配置',
}
export const statuses: Record<string,string> = {
  warning: '警告', queued: '排队中', running: '执行中', restarting: '重启中', done: '成功',
  failed: '失败', cancelled: '已取消', interrupted: '已中断',
}

export const inbox = computed(() => (consoleState.taskInbox as SystemTask[] | undefined) ?? [])
export const isActive = (task: SystemTask) => ['queued', 'running', 'restarting'].includes(task.status)
export function tone(tasks: SystemTask[]) {
  if (tasks.some(t => ['failed', 'error'].includes(t.status))) return 'negative'
  if (tasks.some(t => ['warning', 'interrupted', 'cancelled'].includes(t.status))) return 'warning'
  return tasks.every(t => t.status === 'done') ? 'positive' : 'accent'
}
