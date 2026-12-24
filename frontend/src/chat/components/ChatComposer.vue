<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { useStorage } from '@vueuse/core'
import { ArrowUp, LoaderCircle, Square } from '@lucide/vue'

const props = withDefaults(
  defineProps<{
    disabled?: boolean
    inactive?: boolean
    modelMissing?: boolean
    running?: boolean
    stopping?: boolean
    error?: string
    queueCount?: number
  }>(),
  { disabled: false, inactive: false, modelMissing: false, running: false, stopping: false, error: '', queueCount: 0 },
)
const emit = defineEmits<{ send: [text: string]; stop: [] }>()

const draft = useStorage('sakubot-chat-draft', '')
const input = ref<HTMLTextAreaElement>()
const composing = ref(false)

const MAX_TEXTAREA_HEIGHT = 220

function resize() {
  const element = input.value
  if (!element) return
  element.style.height = 'auto'
  const next = Math.min(element.scrollHeight, MAX_TEXTAREA_HEIGHT)
  element.style.height = `${next}px`
  element.classList.toggle('is-scrollable', element.scrollHeight > MAX_TEXTAREA_HEIGHT)
}

function submit() {
  if (props.disabled || !draft.value.trim()) return
  const value = draft.value
  draft.value = ''
  emit('send', value)
  void nextTick(() => {
    resize()
    input.value?.focus()
  })
}

function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    if (composing.value) return
    submit()
  }
}

watch(draft, () => void nextTick(resize))
onMounted(() => {
  resize()
  input.value?.focus()
})
</script>

<template>
  <div class="composer-inner">
    <div v-if="error" class="composer-banner is-error" role="alert">{{ error }}</div>
    <div v-if="inactive" class="composer-banner">
      主 Agent 已暂停，可在 <a href="/">控制台</a> 重新开启后继续对话。
    </div>
    <div v-else-if="modelMissing" class="composer-banner">
      主 Agent 尚未就绪，请先在 <a href="/#/model">模型与人格</a> 完成配置。
    </div>
    <form class="composer-card" :class="{ 'is-inactive': inactive || modelMissing }" @submit.prevent="submit">
      <textarea
        ref="input"
        v-model="draft"
        rows="1"
        maxlength="100000"
        aria-label="消息内容"
        @input="resize"
        @keydown="keydown"
        @compositionstart="composing = true"
        @compositionend="composing = false"
      ></textarea>
      <button
        v-if="running"
        type="button"
        class="composer-stop"
        title="停止当前运行"
        aria-label="停止当前运行"
        :disabled="stopping"
        @click="emit('stop')"
      >
        <LoaderCircle v-if="stopping" class="spin" :size="16" />
        <Square v-else :size="14" />
      </button>
      <button
        type="submit"
        class="composer-send"
        title="发送"
        aria-label="发送"
        :disabled="disabled || !draft.trim()"
      >
        <ArrowUp :size="19" />
      </button>
    </form>
    <div class="composer-meta">
      <span>Enter 发送 · Shift + Enter 换行</span>
      <span class="composer-meta-right">
        <span v-if="queueCount">排队 {{ queueCount }}</span>
        <span v-if="draft.length">{{ draft.length }} 字</span>
      </span>
    </div>
  </div>
</template>
