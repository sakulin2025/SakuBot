<script setup lang="ts">
import { Brain, LoaderCircle } from '@lucide/vue'
import type { ProcessEntry } from '../types'

defineProps<{ entry: ProcessEntry }>()
</script>

<template>
  <div class="compression-item" :class="{ 'is-failed': entry.status === 'failed' }">
    <LoaderCircle v-if="entry.status === 'running'" class="spin" :size="14" />
    <Brain v-else :size="14" />
    <span v-if="entry.status === 'running'">正在压缩上下文</span>
    <span v-else-if="entry.status === 'failed'">上下文压缩失败</span>
    <span v-else>上下文压缩完成</span>
  </div>
</template>
