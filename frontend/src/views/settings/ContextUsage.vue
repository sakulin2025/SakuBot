<script setup lang="ts">
import { request as callApi } from '../../client'
import { computed, ref } from 'vue'
import { useConsole } from '../../stores/console'

const store = useConsole()
const open = ref(false)
const busy = ref(false)
const error = ref('')
const usage = computed(() => {
  const current = store.status?.main_context_usage
  return current ? `${current.estimated ? '约 ' : ''}${current.percent}%` : '—'
})

function showConfirmation() {
  error.value = ''
  open.value = true
}

async function compressContext() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await callApi('post', '/api/v1/chat/compress-context', { body: { confirmation: '压缩' } })
    open.value = false
    await store.refreshStatus()
    store.toast('已开始压缩')
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '压缩失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="settings-row">
    <span>主对话上下文占用 {{ usage }}</span>
    <SButton type="button" :loading="store.status?.running?.kind === 'compression'" :disabled="!!store.status?.running" @click="showConfirmation">
      手动压缩
    </SButton>
  </div>
  <SDialog :open="open" title="确认压缩主对话上下文" @close="!busy && (open = false)">
    <span v-if="error" class="form-error">{{ error }}</span>
    <template #footer>
      <SButton type="button" :disabled="busy" @click="open = false">取消</SButton>
      <SButton type="button" variant="primary" :loading="busy" @click="compressContext">确认压缩</SButton>
    </template>
  </SDialog>
</template>
