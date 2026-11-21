<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RequestMessageSource } from '../types'
import StructuredValue from './StructuredValue.vue'

const props = defineProps<{
  messages: unknown[]
  sources?: RequestMessageSource[]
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
const messageRole = (value: unknown) => value && typeof value === 'object' && 'role' in value ? String(value.role) : '消息'
const sourceLabel = (source?: RequestMessageSource) => source?.kind ? sourceLabels[source.kind] ?? source.kind : '来源未记录'
</script>

<template>
  <div class="model-messages">
    <article v-for="position in positions" :key="position" class="model-message">
      <div class="message-heading">
        <div class="message-labels">
          <span>{{ messageRole(messages[position]) }}</span>
          <span class="subtle" :title="sources?.[position]?.source">{{ sourceLabel(sources?.[position]) }}</span>
          <span v-if="sources?.[position]?.event_id != null" class="subtle">事件 #{{ sources?.[position]?.event_id }}</span>
        </div>
        <span class="subtle">#{{ position + 1 }}</span>
      </div>
      <StructuredValue :value="messages[position]" />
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
</style>
