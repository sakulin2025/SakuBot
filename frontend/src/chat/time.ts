const WEEKDAYS = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六']

function startOfDay(date: Date): number {
  return Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())
}

export function formatMessageTime(time?: number | null): string {
  if (!time) return '—'
  const date = new Date(time * 1000)
  if (Number.isNaN(date.getTime())) return '—'
  const now = new Date()
  const days = Math.round((startOfDay(now) - startOfDay(date)) / 86400000)
  const hour = date.getHours()
  const minute = String(date.getMinutes()).padStart(2, '0')
  const clock = `${hour}:${minute}`
  if (days === 0) return clock
  if (days === 1) return `昨天 ${clock}`
  if (days > 1 && days <= 7) return `${WEEKDAYS[date.getDay()]} ${clock}`
  return `${date.getMonth() + 1}月${date.getDate()}日 ${String(hour).padStart(2, '0')}:${minute}`
}
