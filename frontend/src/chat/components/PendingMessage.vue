<script setup lang="ts">
import { RotateCcw } from '@lucide/vue'
import type { Pending } from '../types'

defineProps<{ item: Pending }>()
const emit = defineEmits<{ retry: [item: Pending] }>()
</script>

<template>
  <article class="message-user message-pending">
    <div class="message-user-meta">
      <strong>主人</strong>
      <span class="stage-pill" :class="item.status === 'failed' ? 'is-failed' : 'is-pending'">
        {{ item.status === 'failed' ? '发送失败' : '发送中' }}
      </span>
      <div class="message-actions">
        <button
          v-if="item.status === 'failed'"
          type="button"
          class="icon-action"
          title="重新发送"
          aria-label="重新发送"
          @click="emit('retry', item)"
        >
          <RotateCcw :size="15" />
        </button>
      </div>
    </div>
    <div class="message-user-bubble">{{ item.text }}</div>
    <span v-if="item.error" class="message-error" role="alert">{{ item.error }}</span>
  </article>
</template>
