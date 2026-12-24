<script setup lang="ts">
import { computed } from 'vue'
import { RotateCcw, Undo2 } from '@lucide/vue'
import type { Message } from '../types'
import { formatMessageTime } from '../time'
import MessageParts from './MessageParts.vue'

const props = withDefaults(defineProps<{ message: Message; running?: boolean; disabled?: boolean }>(), {
  running: false,
  disabled: false,
})
const emit = defineEmits<{ retry: [id: number]; rollback: [id: number] }>()

const stageLabels: Record<string, string> = {
  queued: '排队中',
  waiting: '待吸收',
  merged: '已合并 · 尚未提交',
  submitted: '已提交模型',
  done: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

const stage = computed(() => stageLabels[props.message.wake_stage || ''] || '')
const showStage = computed(
  () =>
    props.message.role === 'user' &&
    ['pending', 'running', 'failed', 'interrupted'].includes(props.message.status),
)
const sourceLabel = computed(
  () =>
    String(
      props.message.meta.source_label ||
        (props.message.source === 'web-chat' ? '网页' : props.message.source),
    ),
)
const canRetry = computed(() => props.message.kind === 'wake' && props.message.status === 'failed')
const canRollback = computed(() => props.message.kind === 'wake')
</script>

<template>
  <article class="message-user">
    <div class="message-user-meta">
      <strong>{{ message.label || '主人' }}</strong>
      <span v-if="showStage && stage" class="stage-pill" :class="'is-' + message.status">{{ stage }}</span>
      <span>{{ sourceLabel }}</span>
      <time>{{ formatMessageTime(message.at) }}</time>
      <div v-if="canRetry || canRollback" class="message-actions">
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
    <div class="message-user-bubble">
      <MessageParts :text="message.text" :parts="message.meta.parts" />
    </div>
  </article>
</template>
