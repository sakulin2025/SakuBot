<script lang="ts">
import { apiPath } from '../apiPaths'
import { sessionToken } from '../credentials'

const images = new Map<string, { users: number; url: Promise<string> }>()

function acquire(path: string) {
  let entry = images.get(path)
  if (!entry) {
    const url = fetch(apiPath(path.replace(/^\/api\/(?:v1\/)?/, '')), {
      headers: { Authorization: 'Bearer ' + sessionToken() },
      redirect: 'error',
    }).then(async response => {
      if (!response.ok) throw new Error('头像加载失败')
      return URL.createObjectURL(await response.blob())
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

const props = defineProps<{ src?: string; size: number; alt?: string }>()
const image = ref('')
watch(() => props.src, (path, _, onCleanup) => {
  image.value = ''
  if (!path) return
  if (path.startsWith('data:image/')) {
    image.value = path
    return
  }
  if (!/^\/api\/(?:v1\/)?personas\/[\w-]+\/avatar\/[a-f0-9]+$/.test(path)) return
  const entry = acquire(path)
  let active = true
  onCleanup(() => {
    active = false
    if (--entry.users === 0) {
      images.delete(path)
      entry.url.then(url => URL.revokeObjectURL(url), () => {})
    }
  })
  entry.url.then(url => {
    if (active) image.value = url
  }, () => {})
}, { immediate: true })
</script>

<template>
  <img v-if="image" :src="image" :alt="alt || ''" @error="image = ''" />
  <UiIcon v-else name="persona" :size="size" />
</template>
