import { ref } from 'vue'

export type ThemePreference = 'system' | 'light' | 'dark'
export const themePalettes = [
  { value: 'violet', label: '紫罗兰' },
  { value: 'forest', label: '松柏绿' },
  { value: 'bay', label: '海湾蓝' },
  { value: 'terracotta', label: '陶土棕' },
] as const

type ThemePalette = (typeof themePalettes)[number]['value']
const modeKey = 'sakubot-theme'
const paletteKey = 'sakubot-palette'
function readMode(): ThemePreference {
  const value = localStorage.getItem(modeKey)
  return value === 'light' || value === 'dark' ? value : 'system'
}
function readPalette(): ThemePalette {
  const value = localStorage.getItem(paletteKey)
  return themePalettes.find((palette) => palette.value === value)?.value ?? themePalettes[0].value
}
export const themePreference = ref(readMode())
export const themePalette = ref(readPalette())
const system = window.matchMedia('(prefers-color-scheme: dark)')
let initialized = false

function apply() {
  const root = document.documentElement
  root.dataset.theme = themePreference.value === 'system' ? (system.matches ? 'dark' : 'light') : themePreference.value
  root.dataset.palette = themePalette.value
  const canvas = getComputedStyle(root).getPropertyValue('--canvas').trim()
  if (canvas) document.querySelector('meta[name="theme-color"]')?.setAttribute('content', canvas)
  window.dispatchEvent(new Event('sakubot-theme-changed'))
}
export function setTheme(value: ThemePreference) {
  themePreference.value = value
  localStorage.setItem(modeKey, value)
  apply()
}
export function setThemePalette(value: ThemePalette) {
  themePalette.value = value
  localStorage.setItem(paletteKey, value)
  apply()
}
export function initTheme() {
  if (initialized) return
  initialized = true
  apply()
  system.addEventListener('change', apply)
  window.addEventListener('storage', event => {
    if (event.key !== modeKey && event.key !== paletteKey && event.key !== null) return
    themePreference.value = readMode()
    themePalette.value = readPalette()
    apply()
  })
}
