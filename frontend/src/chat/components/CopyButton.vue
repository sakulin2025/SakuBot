<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { Check, Copy } from '@lucide/vue'
import { copyText } from '../markdown'

const props = withDefaults(defineProps<{ text: string; title?: string }>(), { title: '复制' })
const copied = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined

async function click() {
  if (!props.text) return
  if (!(await copyText(props.text))) return
  copied.value = true
  clearTimeout(timer)
  timer = setTimeout(() => {
    copied.value = false
  }, 1600)
}

onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <button
    type="button"
    class="icon-action"
    :title="copied ? '已复制' : title"
    :aria-label="copied ? '已复制' : title"
    @click.stop="click"
  >
    <Check v-if="copied" :size="15" />
    <Copy v-else :size="15" />
  </button>
</template>
