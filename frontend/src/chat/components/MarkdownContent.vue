<script setup lang="ts">
import { computed } from 'vue'
import { copyText, renderMarkdown } from '../markdown'

const props = withDefaults(defineProps<{ text: string; streaming?: boolean }>(), { streaming: false })

const html = computed(() => renderMarkdown(props.text))

function onClick(event: MouseEvent) {
  const button = (event.target as HTMLElement | null)?.closest('[data-copy-code]') as HTMLButtonElement | null
  if (!button) return
  const code = button.closest('.code-block')?.querySelector('code')?.textContent || ''
  if (!code) return
  void copyText(code).then((ok) => {
    if (!ok || !button.isConnected) return
    button.textContent = '已复制'
    button.dataset.copied = 'true'
    window.setTimeout(() => {
      if (!button.isConnected) return
      button.textContent = '复制'
      delete button.dataset.copied
    }, 1600)
  })
}
</script>

<template>
  <div class="markdown-body" :class="{ 'is-streaming': streaming }" @click="onClick" v-html="html"></div>
</template>
