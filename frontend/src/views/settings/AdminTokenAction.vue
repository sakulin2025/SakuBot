<script setup lang="ts">
import { request as callApi } from '../../client'
import { computed, ref } from 'vue'
import SecretInput from '../../components/SecretInput.vue'
import { rememberToken } from '../../credentials'
import { useConsole } from '../../stores/console'

const store = useConsole()
const open = ref(false)
const busy = ref(false)
const token = ref('')
const confirmation = ref('')
const error = ref('')
const mismatch = computed(() => confirmation.value && token.value !== confirmation.value ? '两次输入不一致' : '')

function close() {
  if (busy.value) return
  open.value = false
  token.value = confirmation.value = error.value = ''
}

async function save() {
  if (busy.value || !token.value || token.value !== confirmation.value) return
  const value = token.value
  busy.value = true
  error.value = ''
  try {
    await callApi('patch', '/api/v1/admin-token', { body: { token: value } })
    rememberToken(value)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '修改令牌失败'
    return
  } finally {
    busy.value = false
  }
  close()
  store.toast('管理令牌已修改')
}
</script>

<template>
  <SFormItem icon="key" label="管理令牌">
    <SButton type="button" @click="open = true">修改令牌</SButton>
  </SFormItem>
  <SDialog :open="open" title="修改管理令牌" @close="close">
    <SForm v-if="open" id="admin-token-form" :disabled="busy" @submit="save">
      <SFormItem label="新令牌" for="new-admin-token" required>
        <SecretInput id="new-admin-token" v-model="token" required :maxlength="256" pattern="[!-~]+" />
      </SFormItem>
      <SFormItem label="确认令牌" for="confirm-admin-token" :error="mismatch" required>
        <SecretInput id="confirm-admin-token" v-model="confirmation" required :maxlength="256" pattern="[!-~]+" />
      </SFormItem>
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    </SForm>
    <template #footer>
      <SButton type="button" :disabled="busy" @click="close">取消</SButton>
      <SButton type="submit" form="admin-token-form" variant="primary" :loading="busy"
        :disabled="!token || token !== confirmation">确认修改</SButton>
    </template>
  </SDialog>
</template>
