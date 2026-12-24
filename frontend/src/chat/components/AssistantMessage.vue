<script setup lang="ts">
import { computed } from 'vue'
import type { Message } from '../types'
import { formatMessageTime } from '../time'
import MessageParts from './MessageParts.vue'
import UiIcon from '../../components/UiIcon.vue'

const props = defineProps<{ message: Message }>()
const sourceLabel = computed(() => {
  const label = String(props.message.meta.source_label || '')
  return label === '主对话' ? '' : label
})
const personaName = computed(() => props.message.persona_name || 'SakuBot')
</script>

<template>
  <article class="message-assistant">
    <div class="assistant-avatar" aria-hidden="true">
      <img v-if="message.persona_avatar" :src="message.persona_avatar" alt="" />
      <UiIcon v-else name="persona" :size="18" />
    </div>
    <div class="message-assistant-body">
      <div class="message-head">
        <strong>{{ personaName }}</strong>
        <span v-if="sourceLabel">{{ sourceLabel }}</span>
        <time>{{ formatMessageTime(message.at) }}</time>
      </div>
      <div class="assistant-content">
        <MessageParts :text="message.text" :parts="message.meta.parts" markdown />
      </div>
    </div>
  </article>
</template>
