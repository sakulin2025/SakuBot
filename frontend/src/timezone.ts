import { ref } from 'vue'

export const systemZone = ref('UTC')

export function setSystemZone(name?: string) {
  if (!name || name === systemZone.value) return
  try {
    new Intl.DateTimeFormat('en', { timeZone: name })
    systemZone.value = name
  } catch {
    // Older browsers can lack newly introduced IANA zones.
    systemZone.value = 'UTC'
  }
}
