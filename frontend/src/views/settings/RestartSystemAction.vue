<script setup lang="ts">
import { request as callApi } from '../../client'
import { onMounted, ref } from 'vue'
import { useConsole } from '../../stores/console'

const store = useConsole()
const supported = ref<boolean>()
const open = ref(false)
const busy = ref(false)
const error = ref('')

onMounted(async () => {
  try {
    const status = await callApi('get', '/api/v1/system-control')
    supported.value = status.restart_supported
  } catch {
    // The operation endpoint also checks restart support when submitted.
  }
})

function showDialog() {
  error.value = ''
  open.value = true
}

function closeDialog() {
  if (!busy.value) open.value = false
}

async function restart() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await callApi('post', '/api/v1/system-operations', {
      body: { action: 'system.restart', payload: {} },
    })
    open.value = false
    store.toast('重启请求已提交')
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '提交重启请求失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <SFormItem icon="refresh" label="重启系统">
    <template #description>
      <span id="restart-system-description">重启 SakuBot，该操作 Agent 也能执行</span>
      <span v-if="supported === false">（当前启动方式不支持内部重启）</span>
    </template>
    <SButton type="button" aria-describedby="restart-system-description" :disabled="supported === false" @click="showDialog">重启</SButton>
  </SFormItem>
  <SDialog :open="open" title="重启系统" @close="closeDialog">
    <div class="form-body">
      <span>确定要重启系统吗？</span>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </div>
    <template #footer>
      <SButton type="button" :disabled="busy" @click="closeDialog">取消</SButton>
      <SButton type="button" variant="primary" :loading="busy" @click="restart">确认重启</SButton>
    </template>
  </SDialog>
</template>
