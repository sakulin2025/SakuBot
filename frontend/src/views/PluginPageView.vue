<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import type { PluginPage } from '../types'
import { useConsole } from '../stores/console'
import { sessionToken, unauthorized } from '../credentials'
import embeddedTheme from '../plugin-sdk/embedded-theme.css?url'
const props = defineProps<{ page: PluginPage }>()
const frame = ref<HTMLIFrameElement>()
const store = useConsole()
const router = useRouter()
function host() {
  const { theme, palette } = document.documentElement.dataset
  try {
    const page = frame.value?.contentDocument
    if (page) {
      if (theme) page.documentElement.dataset.theme = theme
      if (palette) page.documentElement.dataset.palette = palette
      if (!page.getElementById('sakubot-palette')) {
        const stylesheet = page.createElement('link')
        stylesheet.id = 'sakubot-palette'
        stylesheet.rel = 'stylesheet'
        stylesheet.href = new URL(embeddedTheme, location.href).href
        page.head.append(stylesheet)
      }
    }
  } catch { /* Plugin pages outside this origin manage their own appearance. */ }
  frame.value?.contentWindow?.postMessage(
    {
      type: 'sakubot:host',
      token: sessionToken(),
      plugin: props.page.plugin_id,
      page: props.page.id,
      main_session: store.status?.main_session || '',
      api_version: 1,
      theme,
      palette,
    },
    location.origin,
  )
}
function receive(event: MessageEvent) {
  if (event.origin !== location.origin || event.source !== frame.value?.contentWindow) return
  const data = event.data
  if (!data || typeof data !== 'object') return
  switch (data.type) {
    case 'sakubot:ready':
      host()
      break
    case 'sakubot:toast':
      store.toast(String(data.text || ''), Boolean(data.error))
      break
    case 'sakubot:unauthorized':
      unauthorized(typeof data.token === 'string' ? data.token : sessionToken())
      break
    case 'sakubot:refresh':
      store.refresh().catch(() => store.toast('刷新失败', true))
      break
    case 'sakubot:navigate':
      if (typeof data.path === 'string' && data.path.startsWith('/') && !data.path.startsWith('//'))
        router.push(data.path)
      break
  }
}
onMounted(() => { window.addEventListener('message', receive); window.addEventListener('sakubot-token-changed', host); window.addEventListener('sakubot-theme-changed', host) })
onUnmounted(() => { window.removeEventListener('message', receive); window.removeEventListener('sakubot-token-changed', host); window.removeEventListener('sakubot-theme-changed', host) })
</script>
<template>
  <iframe
    ref="frame"
    :key="page.url"
    :src="page.url"
    :title="page.title"
    class="plugin-frame"
    @load="host"
  ></iframe>
</template>
