<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, formatDate } from '../api'
import { consoleState, connected } from '../consoleState'
import { inbox, isActive, labels, statuses, tone } from '../systemOperations'
import { useConsole } from '../stores/console'
import UiBadge from './UiBadge.vue'

const store = useConsole()
const open = ref(false)
const pending = ref('')
const dot = ref<HTMLButtonElement>()
const wave = ref<{ x: number; y: number; radius: number }>()
const color = computed(() => 'var(--' + tone(inbox.value) + ')')
const done = computed(() => inbox.value.filter(t => !isActive(t)).map(t => t.id))
const label = computed(() => '系统任务（' + inbox.value.length + '）')
watch(() => consoleState.pluginTaskRevision, revision => {
  if (revision) void store.refresh().catch(() => store.toast('刷新插件列表失败', true))
})
watch(() => inbox.value.length, (count, previous) => {
  if (!count) {
    open.value = false
    wave.value = undefined
  } else if (!previous && dot.value && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const rect = dot.value.getBoundingClientRect()
    const x = rect.left + rect.width / 2
    const y = rect.top + rect.height / 2
    wave.value = { x, y, radius: Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y)) }
  }
}, { flush: 'post' })

async function submit(id?: string) {
  if (pending.value) return
  pending.value = id || 'read'
  try {
    await api(id ? 'system-tasks/' + id + '/retry' : 'system-tasks/read',
      { method: 'POST', body: id ? undefined : done.value })
  } catch (error) {
    store.toast(error instanceof Error ? error.message : '任务操作失败', true)
  } finally {
    pending.value = ''
  }
}
</script>
<template>
  <button v-if="inbox.length" ref="dot" class="task-dot" :style="{color}" :title="label"
    :aria-label="label" :aria-expanded="open" @click="open = !open" />
  <Teleport to="body">
    <div v-if="wave" class="task-wave" aria-hidden="true"
      :style="{color, '--x':wave.x+'px', '--y':wave.y+'px', '--r':wave.radius+'px'}"
      @animationend="wave = undefined" />
    <Transition name="tray">
      <aside v-if="open" class="task-inbox" aria-label="系统任务">
        <header>
          <strong>{{ label }}</strong>
          <SButton size="small" :disabled="!connected || !done.length || !!pending"
            :loading="pending === 'read'" @click="submit()">全部已读</SButton>
          <SButton class="icon-button" icon="close" aria-label="关闭系统任务" @click="open = false" />
        </header>
        <section>
          <SCard v-for="task in inbox" :key="task.id" class="task-card">
            <div class="line">
              <strong>{{ task.action === 'plugin.task' ? task.title : labels[task.action] || task.action }}</strong>
              <UiBadge :status="task.status" :label="statuses[task.status]" />
            </div>
            <div v-if="task.title && task.action !== 'plugin.task'" class="target">{{ task.title }}</div>
            <div v-if="isActive(task)" class="line">
              <progress max="100" :value="task.progress ?? undefined" />
              <span v-if="task.progress !== null">{{ task.progress }}%</span>
            </div>
            <div v-if="task.error || task.stage" class="message" :style="{color:'var(--'+tone([task])+')'}">
              {{ task.error || task.stage }}
            </div>
            <div class="line">
              <small>{{ formatDate(task.created) }} · {{ task.requester }}</small>
              <SButton v-if="task.retryable" size="small" icon="refresh" :loading="pending === task.id"
                :disabled="!connected || !!pending" @click="submit(task.id)">重试</SButton>
            </div>
          </SCard>
        </section>
        <RouterLink to="/activity?tab=tasks" @click="open = false">查看任务历史</RouterLink>
      </aside>
    </Transition>
  </Teleport>
</template>
<style scoped>
.task-dot { display: grid; place-items: center; width: 24px; height: 32px; padding: 0; border: 0; background: transparent; cursor: pointer; transition: color .2s; }
.task-dot::after { content: ''; width: 10px; height: 10px; border-radius: 50%; background: currentColor; box-shadow: 0 0 0 4px color-mix(in srgb,currentColor 13%,transparent); }
.task-wave { position: fixed; inset: 0; z-index: 1200; pointer-events: none; background: currentColor; animation: spread .85s ease-out forwards; }
@keyframes spread {
  from { clip-path: circle(0 at var(--x) var(--y)); opacity: .24; }
  60% { opacity: .08; }
  to { clip-path: circle(var(--r) at var(--x) var(--y)); opacity: 0; }
}
.task-inbox { position: fixed; z-index: 90; inset: var(--topbar-height) 0 0 auto; width: min(390px,100vw); background: var(--canvas); border-left: 1px solid var(--border); box-shadow: var(--shadow-raised); display: flex; flex-direction: column; }
header, .line { display: flex; align-items: center; gap: 10px; justify-content: space-between; }
header, a { padding: 14px 16px; background: var(--surface); }
header { border-bottom: 1px solid var(--border); }
header strong { margin-right: auto; font-size: 15px; }
section { flex: 1; overflow-y: auto; overscroll-behavior: contain; padding: 14px; }
.task-card { padding: 14px; overflow-wrap: anywhere; margin-bottom: 10px; }
.task-card > * + * { margin-top: 8px; }
small, .target { color: var(--muted); }
progress { flex: 1; min-width: 0; height: 8px; accent-color: var(--accent); }
a { text-align: center; color: var(--accent); border-top: 1px solid var(--border); }
@media (prefers-reduced-motion: no-preference) {
  .tray-enter-active, .tray-leave-active { transition: transform .2s ease; }
  .tray-enter-from, .tray-leave-to { transform: translateX(100%); }
}
</style>
