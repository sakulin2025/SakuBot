<script setup lang="ts">
import { computed } from 'vue'
import type { ChatPersona, ModelStep } from '../types'
import MarkdownContent from './MarkdownContent.vue'
import UiIcon from '../../components/UiIcon.vue'

const props = defineProps<{ step?: ModelStep; persona?: ChatPersona | null }>()
const personaName = computed(() => props.persona?.persona_name || 'SakuBot')
</script>

<template>
  <article class="message-assistant is-streaming">
    <div class="assistant-avatar" aria-hidden="true">
      <img v-if="persona?.persona_avatar" :src="persona.persona_avatar" alt="" />
      <UiIcon v-else name="persona" :size="18" />
    </div>
    <div class="message-assistant-body">
      <div class="message-head">
        <strong>{{ personaName }}</strong>
        <span class="live-dot" aria-hidden="true"></span>
        <span>生成中</span>
      </div>
      <div v-if="step?.content" class="assistant-content">
        <MarkdownContent :text="step.content" streaming />
      </div>
      <div v-else class="typing-dots" aria-label="正在思考">
        <i></i>
        <i></i>
        <i></i>
      </div>
    </div>
  </article>
</template>
