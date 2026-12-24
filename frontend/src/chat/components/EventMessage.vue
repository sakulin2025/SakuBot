<script setup lang="ts">
import { computed } from 'vue'
import { Radio, RotateCcw, Undo2 } from '@lucide/vue'
import type { Message } from '../types'
import { formatMessageTime } from '../time'

const props = withDefaults(defineProps<{ message: Message; running?: boolean; disabled?: boolean }>(), {
  running: false,
  disabled: false,
})
const emit = defineEmits<{ retry: [id: number]; rollback: [id: number] }>()

const canRetry = computed(() => props.message.kind === 'wake' && props.message.status === 'failed')
const canRollback = computed(() => props.message.kind === 'wake')
</script>

<template>
  <article class="event-card" :class="{ 'is-failed': message.status === 'failed' }">
    <div class="event-head">
      <span class="event-icon"><Radio :size="14" /></span>
      <strong>{{ message.label || message.source }}</strong>
      <span class="event-source">{{ message.source }}</span>
      <time>{{ formatMessageTime(message.at) }}</time>
      <div class="message-actions">
        <button
          v-if="canRetry"
          type="button"
          class="icon-action"
          :title="disabled ? '当前已暂停' : '重试'"
          aria-label="重试"
          :disabled="disabled"
          @click="emit('retry', message.id)"
        >
          <RotateCcw :size="15" />
        </button>
        <button
          v-if="canRollback"
          type="button"
          class="icon-action"
          :title="running ? '运行中无法回退' : '回退到此消息之前'"
          aria-label="回退到此消息之前"
          :disabled="running"
          @click="emit('rollback', message.id)"
        >
          <Undo2 :size="15" />
        </button>
      </div>
    </div>
    <div class="event-text">{{ message.text }}</div>
  </article>
</template>
