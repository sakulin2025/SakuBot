<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { api } from '../../api'
import { useConsole } from '../../stores/console'

const store = useConsole()
const supported = ref<boolean>()
const open = ref(false)
const busy = ref(false)
const error = ref('')
const draft = reactive({ reason: '', progress: '', resume: '', send_result_to_source: true })

onMounted(async () => {
  try {
    const status = await api<{ restart_supported: boolean }>('system-control')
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
  const reason = draft.reason.trim()
  if (!reason || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await api('system-operations', {
      body: { action: 'system.restart', payload: { ...draft, reason } },
    })
    open.value = false
    Object.assign(draft, { reason: '', progress: '', resume: '', send_result_to_source: true })
    store.toast('重启请求已加入队列')
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '提交重启请求失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <SButton type="button" aria-describedby="restart-system-description" :disabled="supported === false" @click="showDialog">
    重启系统
  </SButton>
  <small id="restart-system-description" class="field-state">重启 SakuBot，该操作 Agent 也能执行。</small>
  <span v-if="supported === false" class="field-state">当前启动方式不支持内部重启</span>
  <SDialog :open="open" title="重启系统" @close="closeDialog">
    <SForm id="restart-system" :disabled="busy" @submit="restart">
      <SFormItem label="重启原因" for="restart-reason" required>
        <SInput id="restart-reason" v-model="draft.reason" required :maxlength="2000" />
      </SFormItem>
      <SFormItem label="当前进度" for="restart-progress">
        <STextarea id="restart-progress" v-model="draft.progress" :maxlength="20000" />
      </SFormItem>
      <SFormItem label="重启后目标" for="restart-resume">
        <STextarea id="restart-resume" v-model="draft.resume" :maxlength="20000" />
      </SFormItem>
      <label class="checkbox-field">
        <SCheckbox v-model="draft.send_result_to_source" />
        向主对话源报告续办结果
      </label>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </SForm>
    <template #footer>
      <SButton type="button" :disabled="busy" @click="closeDialog">取消</SButton>
      <SButton type="submit" form="restart-system" variant="primary" :loading="busy" :disabled="!draft.reason.trim()">
        确认重启
      </SButton>
    </template>
  </SDialog>
</template>
