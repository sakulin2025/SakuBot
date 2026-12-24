<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { LoaderCircle } from '@lucide/vue'
import { sessionToken } from '../credentials'
import { useChatStore } from './store'
import ChatLogin from './ChatLogin.vue'
import ChatPage from './ChatPage.vue'

const store = useChatStore()

function onUnauthorized(event: Event) {
  const token = (event as CustomEvent<{ token?: string }>).detail?.token
  if (!store.authenticated || (token && token !== sessionToken())) return
  store.expireSession()
}

onMounted(() => {
  window.addEventListener('sakubot-unauthorized', onUnauthorized)
  void store.initialize()
})
onUnmounted(() => {
  window.removeEventListener('sakubot-unauthorized', onUnauthorized)
})
</script>

<template>
  <div v-if="!store.ready" class="chat-boot">
    <span class="chat-brand-logo" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 32 32" fill="none">
        <path d="M24 8H13a5 5 0 000 10h6a4 4 0 010 8H8" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" />
      </svg>
    </span>
    <LoaderCircle class="spin" :size="20" />
  </div>
  <ChatLogin v-else-if="!store.authenticated" />
  <ChatPage v-else />
</template>
