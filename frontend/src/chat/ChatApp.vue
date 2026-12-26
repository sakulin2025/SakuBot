<script setup lang="ts">
import BrandLogo from '../components/BrandLogo.vue'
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
    <BrandLogo />
    <LoaderCircle class="spin" :size="20" />
  </div>
  <ChatLogin v-else-if="!store.authenticated" />
  <ChatPage v-else />
</template>
