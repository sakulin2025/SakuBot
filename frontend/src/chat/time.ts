import { computed } from 'vue'
import { systemZone } from '../timezone'

const WEEKDAYS = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六']
const clockFormat = computed(() => new Intl.DateTimeFormat('en-GB', {
  timeZone: systemZone.value, year: 'numeric', month: 'numeric', day: 'numeric',
  hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
}))

function wallTime(date: Date) {
  const parts = Object.fromEntries(clockFormat.value.formatToParts(date).map(p => [p.type, Number(p.value)]))
  return new Date(Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute))
}

export function formatMessageTime(time?: number | null): string {
  if (!time || !Number.isFinite(new Date(time * 1000).getTime())) return '—'
  const date = wallTime(new Date(time * 1000))
  const now = wallTime(new Date())
  const days = Math.floor(now.getTime() / 86400000) - Math.floor(date.getTime() / 86400000)
  const hour = date.getUTCHours()
  const minute = String(date.getUTCMinutes()).padStart(2, '0')
  const clock = `${hour}:${minute}`
  if (days === 0) return clock
  if (days === 1) return `昨天 ${clock}`
  if (days > 1 && days <= 7) return `${WEEKDAYS[date.getUTCDay()]} ${clock}`
  return `${date.getUTCMonth() + 1}月${date.getUTCDate()}日 ${String(hour).padStart(2, '0')}:${minute}`
}
