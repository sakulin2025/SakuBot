import { computed, inject, onScopeDispose, provide, ref, shallowReactive, watch } from 'vue'
import type { InjectionKey } from 'vue'

interface SaveJob {
  pending: () => boolean
  error: () => string
  prepare: (manual: boolean) => (() => Promise<void>) | undefined
}

const saveKey: InjectionKey<ReturnType<typeof provideSettingsSave>> = Symbol('settings-save')
const inputDelay = 600

export function provideSettingsSave() {
  const jobs = shallowReactive(new Set<SaveJob>())
  const saving = ref(false)
  const dirty = computed(() => [...jobs].some(job => job.pending()))
  const error = computed(() => [...jobs].map(job => job.error()).find(Boolean) || '')
  let timer: ReturnType<typeof setTimeout> | undefined
  let flight: Promise<void> | undefined
  let changedDuringSave = false

  function schedule() {
    clearTimeout(timer)
    if (flight) changedDuringSave = true
    else timer = setTimeout(() => { void flush(false) }, inputDelay)
  }

  function flush(manual: boolean) {
    clearTimeout(timer)
    if (flight) return flight
    const pending = [...jobs].map(job => job.prepare(manual))
    if (!pending.some(Boolean)) return Promise.resolve()
    saving.value = true
    flight = Promise.resolve().then(async () => {
      for (const save of pending) await save?.()
    }).finally(() => {
      flight = undefined
      saving.value = false
      if (changedDuringSave && dirty.value) schedule()
      changedDuringSave = false
    })
    return flight
  }

  const saveNow = () => flush(true)

  function register<T>(draft: () => T | null, save: (snapshot: T) => Promise<void>, validate?: () => string) {
    const problem = ref('')
    const serialized = computed(() => JSON.stringify(draft()))
    const job: SaveJob = {
      pending: () => serialized.value !== 'null',
      error: () => problem.value,
      prepare(manual) {
        const snapshot = draft()
        if (snapshot === null || (problem.value && !manual)) return
        const version = serialized.value
        return async () => {
          if (version !== serialized.value || !jobs.has(job)) return
          problem.value = validate?.() || ''
          if (problem.value) return
          try {
            await save(snapshot)
          } catch (exc) {
            if (version === serialized.value) problem.value = exc instanceof Error ? exc.message : '保存失败'
          }
        }
      },
    }
    jobs.add(job)
    watch(serialized, () => {
      problem.value = ''
      if (job.pending()) schedule()
    })
    onScopeDispose(() => jobs.delete(job))
  }

  onScopeDispose(() => clearTimeout(timer))
  const coordinator = { dirty, error, saving, register, saveNow }
  provide(saveKey, coordinator)
  return coordinator
}

export function useSettingsSave() {
  const coordinator = inject(saveKey)
  if (!coordinator) throw new Error('设置页保存状态未初始化')
  return coordinator
}

export function settingsChanges<T extends object>(current: T, saved: T): Partial<T> {
  return Object.fromEntries(Object.entries(current).filter(([key, value]) =>
    JSON.stringify(value) !== JSON.stringify(saved[key as keyof T]),
  )) as Partial<T>
}
