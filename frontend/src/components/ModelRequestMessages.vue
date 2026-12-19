<script setup lang="ts">
import { computed, ref } from 'vue'
import type { MessageTailDecision, RequestMessageSource } from '../types'
import StructuredValue from './StructuredValue.vue'
import MessageTailDetails from './MessageTailDetails.vue'

const props = defineProps<{
  messages: unknown[]
  sources?: RequestMessageSource[]
  tails?: (MessageTailDecision | null | undefined)[]
  messagePositions?: number[]
  sendOrder?: boolean
}>()
const expanded = ref(false)
const sourceLabels: Record<string, string> = {
  system: '系统提示',
  summary: '压缩摘要',
  history: '永久历史',
  pending: '待写入上下文',
  wake: '唤醒正文',
  wake_context: '唤醒资料',
  source_change: '主会话源变更',
  temporary: '临时注入',
  assistant: '本轮模型响应',
  tool: '工具结果',
}
const positions = computed(() => {
  const count = props.messages.length
  if (props.sendOrder) return Array.from({ length: count }, (_, index) => index)
  return Array.from({ length: expanded.value ? count : Math.min(count, 10) }, (_, index) => count - index - 1)
})
const record = (value: unknown) => value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
const imageData = /^data:image\/(?:png|jpe?g|gif|webp|avif|bmp);base64,/i
const without = (value: Record<string, unknown>, key: string) => Object.fromEntries(Object.entries(value).filter(([name]) => name !== key))
const rows = computed(() => positions.value.map((position) => {
  const message = props.messages[position]
  const content = record(message).content
  const parts = Array.isArray(content) ? content.map((part: unknown) => {
    const value = record(part)
    if (value.type === 'image_url') {
      const { url, ...details } = record(value.image_url)
      if (typeof url === 'string' && imageData.test(url)) return { image: url, details }
    }
    if (value.type === 'input_audio' && typeof record(value.input_audio).data === 'string') {
      return { audio: true, details: without(record(value.input_audio), 'data') }
    }
    return { value: part }
  }) : undefined
  return { position, role: record(message).role || '消息', parts, details: parts ? without(record(message), 'content') : message }
}))
const sourceLabel = (source?: RequestMessageSource) => source?.kind ? sourceLabels[source.kind] ?? source.kind : '来源未记录'
</script>

<template>
  <div class="model-messages">
    <article v-for="{ position, role, parts, details } in rows" :key="position" class="model-message">
      <div class="message-heading">
        <div class="message-labels">
          <span>{{ role }}</span>
          <span class="subtle" :title="sources?.[position]?.source">{{ sourceLabel(sources?.[position]) }}</span>
          <span v-if="sources?.[position]?.event_id != null" class="subtle">事件 #{{ sources?.[position]?.event_id }}</span>
        </div>
        <span class="subtle">#{{ (messagePositions?.[position] ?? position) + 1 }}</span>
      </div>
      <StructuredValue :value="details" />
      <div v-if="parts?.length" class="message-parts">
        <div v-for="(part, index) in parts" :key="index" class="message-part">
          <template v-if="part.image">
            <img :src="part.image" alt="消息图片" loading="lazy" decoding="async" />
            <StructuredValue v-if="Object.keys(part.details).length" :value="part.details" />
          </template>
          <template v-else-if="part.audio">
            <span>内嵌音频</span>
            <StructuredValue v-if="Object.keys(part.details).length" :value="part.details" />
          </template>
          <StructuredValue v-else :value="part.value" />
        </div>
      </div>
      <MessageTailDetails v-if="tails?.[position] || sources?.[position]?.kind === 'wake'" :tail="tails?.[position]" />
    </article>
    <SButton v-if="!sendOrder && messages.length > 10" class="button" @click="expanded = !expanded">
      {{ expanded ? '收起' : `显示全部 ${messages.length} 条` }}
    </SButton>
  </div>
</template>

<style scoped>
.model-messages { display: grid; gap: 12px; min-width: 0; }
.model-message { min-width: 0; border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
.message-heading, .message-labels { display: flex; gap: 12px; align-items: baseline; }
.message-heading { justify-content: space-between; font-weight: 600; margin-bottom: 10px; }
.message-labels { flex-wrap: wrap; }
.message-parts, .message-part { display: grid; gap: 8px; min-width: 0; }
.message-parts { margin-top: 12px; }
.message-part img { max-width: 100%; max-height: 360px; object-fit: contain; }
</style>
