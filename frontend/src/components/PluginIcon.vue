<script lang="ts">
import { apiPath } from '../apiPaths'
import { sessionToken } from '../credentials'

const DATA_ICON_RE = /^data:image\/(?:png|jpeg|webp|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/
const API_ICON_RE =
  /^\/api\/(?:v1\/)?plugins\/[a-z][a-z0-9_]{0,40}(?:(?:@|%40)[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)?\/icon\/[a-f0-9]{24}$/

const images = new Map<string, { users: number; url: Promise<{ src: string; svg: boolean }> }>()

function acquire(path: string) {
  let entry = images.get(path)
  if (!entry) {
    const url = fetch(apiPath(path.replace(/^\/api\/(?:v1\/)?/, '')), {
      headers: { Authorization: 'Bearer ' + sessionToken() },
      redirect: 'error',
    })
      .then(async (response) => {
        if (!response.ok) throw new Error('插件图标加载失败')
        const blob = await response.blob()
        return { src: URL.createObjectURL(blob), svg: blob.type.split(';')[0] === 'image/svg+xml' }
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

const props = defineProps<{
  plugin: {
    icon?: string
    icon_url?: string
    icon_data?: string
    icon_background?: string
    icon_monochrome?: boolean
  }
  small?: boolean
}>()

const image = ref<{ src: string; svg: boolean }>()
watch(
  () => props.plugin.icon_url || props.plugin.icon_data,
  (path, _, onCleanup) => {
    image.value = undefined
    if (!path) return
    if (DATA_ICON_RE.test(path)) {
      image.value = { src: path, svg: path.startsWith('data:image/svg+xml;') }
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
          ({ src }) => URL.revokeObjectURL(src),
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
  <span
    class="plugin-tile"
    :class="{ small }"
    :style="{ backgroundColor: plugin.icon_background }"
    aria-hidden="true"
  >
    <span
      v-if="image?.svg && plugin.icon_monochrome"
      class="vector monochrome"
      :style="{ maskImage: 'url(' + image.src + ')' }"
    />
    <img
      v-else-if="image"
      :key="image.src"
      :src="image.src"
      :class="{ vector: image.svg }"
      alt=""
      @error="image = undefined"
    />
    <UiIcon v-else :name="plugin.icon || 'plugins'" />
  </span>
</template>

<style scoped>
.plugin-tile {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 48px;
  aspect-ratio: 1;
  border-radius: 25%;
  overflow: hidden;
  background: var(--accent-soft);
  color: var(--accent);
  grid-template: 100% / 100%;
}
@media (max-width: 700px) {
  .plugin-tile { width: 40px; }
}
.plugin-tile.small { width: 20px; }
.plugin-tile img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: center;
}
.plugin-tile .vector,
.plugin-tile :deep(svg) {
  width: 68%;
  height: 68%;
  object-fit: contain;
}
.monochrome {
  background-color: currentColor;
  mask: center / contain no-repeat;
  mask-mode: alpha;
}
</style>
