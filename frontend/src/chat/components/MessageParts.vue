<script setup lang="ts">
import { computed } from 'vue'
import MarkdownContent from './MarkdownContent.vue'

interface Part {
  type: string
  text?: string
  url?: string
  name?: string
}

const props = withDefaults(
  defineProps<{ text: string; parts?: unknown; markdown?: boolean; streaming?: boolean }>(),
  { parts: undefined, markdown: false, streaming: false },
)

const parts = computed<Part[]>(() =>
  Array.isArray(props.parts)
    ? props.parts.filter(
        (item): item is Part => !!item && typeof item === 'object' && typeof (item as Part).type === 'string',
      )
    : [],
)

function safeUrl(value?: string) {
  if (!value) return ''
  try {
    const parsed = new URL(value, window.location.origin)
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.href : ''
  } catch {
    return ''
  }
}
</script>

<template>
  <div v-if="parts.length" class="message-parts">
    <template v-for="(part, index) in parts" :key="index">
      <template v-if="part.type === 'text'">
        <MarkdownContent v-if="markdown" :text="part.text || ''" :streaming="streaming" />
        <span v-else class="plain-text">{{ part.text }}</span>
      </template>
      <a
        v-else-if="part.type === 'image' && safeUrl(part.url)"
        class="media-image-link"
        :href="safeUrl(part.url)"
        target="_blank"
        rel="noopener noreferrer"
      >
        <img :src="safeUrl(part.url)" :alt="part.name || '图片'" loading="lazy" referrerpolicy="no-referrer" />
      </a>
      <video
        v-else-if="part.type === 'video' && safeUrl(part.url)"
        class="media-video"
        :src="safeUrl(part.url)"
        controls
        preload="metadata"
      ></video>
      <audio
        v-else-if="part.type === 'audio' && safeUrl(part.url)"
        class="media-audio"
        :src="safeUrl(part.url)"
        controls
        preload="metadata"
      ></audio>
      <a
        v-else-if="safeUrl(part.url)"
        class="media-file"
        :href="safeUrl(part.url)"
        target="_blank"
        rel="noopener noreferrer"
      >
        {{ part.name || '文件' }}
      </a>
      <span v-else class="media-missing">
        {{
          part.name ||
          ({ image: '图片', video: '视频', audio: '语音', file: '文件' } as Record<string, string>)[part.type] ||
          part.type
        }}
      </span>
    </template>
  </div>
  <MarkdownContent v-else-if="markdown" :text="text" :streaming="streaming" />
  <span v-else class="plain-text">{{ text }}</span>
</template>
