<script lang="ts">
import { sessionToken } from '../credentials'

const DATA_ICON_RE = /^data:image\/(?:png|jpeg|webp|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/
const API_ICON_RE =
  /^\/api\/plugins\/[a-z][a-z0-9_]{0,40}(?:(?:@|%40)[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)?\/icon\/[a-f0-9]{24}$/

const images = new Map<string, { users: number; url: Promise<string> }>()

function acquire(path: string) {
  let entry = images.get(path)
  if (!entry) {
    const url = fetch(path, {
      headers: { Authorization: 'Bearer ' + sessionToken() },
      redirect: 'error',
    })
      .then(async (response) => {
        if (!response.ok) throw new Error('插件图标加载失败')
        return URL.createObjectURL(await response.blob())
      })
      .catch((error) => {
        if (images.get(path) === entry) images.delete(path)
        throw error
      })
    entry = { users: 0, url }
    images.set(path, entry)
  }
  entry.users++
  return entry
}
</script>

<script setup lang="ts">
import { ref, watch } from 'vue'
import UiIcon from './UiIcon.vue'

const props = withDefaults(
  defineProps<{ src?: string; fallback?: string; size?: number; alt?: string }>(),
  { fallback: 'plugins', size: 26, alt: '' },
)

const image = ref('')

watch(
  () => props.src,
  (path, _, onCleanup) => {
    image.value = ''
    if (!path) return
    if (DATA_ICON_RE.test(path)) {
      image.value = path
      return
    }
    if (!API_ICON_RE.test(path)) return
    const entry = acquire(path)
    let active = true
    onCleanup(() => {
      active = false
      if (--entry.users === 0) {
        if (images.get(path) === entry) images.delete(path)
        entry.url.then(
          (url) => URL.revokeObjectURL(url),
          () => {},
        )
      }
    })
    entry.url.then(
      (url) => {
        if (active) image.value = url
      },
      () => {},
    )
  },
  { immediate: true },
)
</script>

<template>
  <img v-if="image" :src="image" :alt="alt" class="plugin-icon-image" @error="image = ''" />
  <UiIcon v-else :name="fallback || 'plugins'" :size="size" />
</template>
