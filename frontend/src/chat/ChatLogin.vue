<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, Eye, EyeOff, LoaderCircle } from '@lucide/vue'
import { useChatStore } from './store'

const store = useChatStore()
const token = ref('')
const reveal = ref(false)
const submitting = ref(false)
const error = ref('')

async function submit() {
  if (submitting.value || !token.value.trim()) return
  submitting.value = true
  error.value = ''
  try {
    await store.login(token.value)
    token.value = ''
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message || '登录失败' : '登录失败'
  } finally {
    submitting.value = false
  }
}

const canSubmit = computed(() => !!token.value.trim() && !submitting.value)
</script>

<template>
  <div class="login-screen">
    <div class="login-glow" aria-hidden="true"></div>
    <form class="login-card" @submit.prevent="submit">
      <div class="login-brand">
        <span class="chat-brand-logo" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 32 32" fill="none">
            <path
              d="M24 8H13a5 5 0 000 10h6a4 4 0 010 8H8"
              stroke="currentColor"
              stroke-width="3.4"
              stroke-linecap="round"
            />
          </svg>
        </span>
        <span>SakuBot</span>
      </div>
      <h1>进入主对话</h1>
      <p class="login-copy">使用控制台管理令牌登录，网页主对话始终与你的 Agent 同步。</p>
      <label class="login-label" for="chat-admin-token">管理令牌</label>
      <div class="login-input-wrap">
        <input
          id="chat-admin-token"
          v-model="token"
          :type="reveal ? 'text' : 'password'"
          autocomplete="new-password"
          placeholder="输入管理令牌"
          required
        />
        <button
          type="button"
          class="login-reveal"
          :aria-label="reveal ? '隐藏令牌' : '显示令牌'"
          @click="reveal = !reveal"
        >
          <EyeOff v-if="reveal" :size="17" />
          <Eye v-else :size="17" />
        </button>
      </div>
      <p v-if="error" class="login-error" role="alert">{{ error }}</p>
      <button type="submit" class="button primary login-submit" :disabled="!canSubmit">
        <LoaderCircle v-if="submitting" class="spin" :size="17" />
        <template v-else>登录 <ArrowRight :size="17" /></template>
      </button>
      <a class="login-console-link" href="/">返回控制台</a>
    </form>
  </div>
</template>
