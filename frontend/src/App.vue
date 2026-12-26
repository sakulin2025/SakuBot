<script setup lang="ts">
import BrandLogo from './components/BrandLogo.vue'
import { onMounted, onUnmounted, ref } from 'vue'
import { useConsole } from './stores/console'
import AppShell from './components/AppShell.vue'
import UiIcon from './components/UiIcon.vue'
import SecretInput from './components/SecretInput.vue'
import { rememberedToken, sessionToken } from './credentials'
const store = useConsole()
const token = ref('')
const loading = ref(true)
const submitting = ref(false)
const failed = ref(false)
let interval: ReturnType<typeof setTimeout>
let stopped = false
async function poll() {
  try {
    if (store.authenticated && !document.hidden) await store.refreshStatus()
  } catch { /* Retry on the next tick. */ }
  finally { if (!stopped) interval = setTimeout(poll, 5000) }
}
function navigationFailed(event: Event) {
  store.toast((event as CustomEvent<string>).detail || '页面加载失败', true)
}
let recovering = false
async function unauthorized(event: Event) {
  const failedToken = (event as CustomEvent<{ token?: string }>).detail?.token
  if (recovering || !store.authenticated || (failedToken && failedToken !== sessionToken())) return
  recovering = true
  try {
    const saved = rememberedToken()
    if (saved) await store.login(saved)
    else store.logout(false)
  } catch {
    store.logout(false)
  } finally {
    recovering = false
  }
}
function credentialsChanged(event: StorageEvent) {
  if (event.key === 'sakubot-token' && event.newValue && event.newValue !== sessionToken() && store.authenticated && !recovering) {
    recovering = true
    void store.login(event.newValue).catch(() => store.logout(false)).finally(() => { recovering = false })
  }
}
async function login() {
  submitting.value = true
  failed.value = false
  try {
    await store.login(token.value)
    token.value = ''
  } catch {
    failed.value = true
  } finally {
    submitting.value = false
  }
}
onMounted(async () => {
  window.addEventListener('sakubot-unauthorized', unauthorized)
  window.addEventListener('storage', credentialsChanged)
  window.addEventListener('sakubot-navigation-error', navigationFailed)
  const saved = sessionToken() || rememberedToken()
  if (saved) {
    try {
      await store.login(saved)
    } catch {
      /* Show login. */
    }
  }
  loading.value = false
  interval = setTimeout(poll, 5000)
})
onUnmounted(() => {
  stopped = true
  clearTimeout(interval)
  window.removeEventListener('sakubot-unauthorized', unauthorized)
  window.removeEventListener('storage', credentialsChanged)
  window.removeEventListener('sakubot-navigation-error', navigationFailed)
})
</script>
<template>
  <div v-if="loading" class="boot-screen">
    <BrandLogo :size="44" />
    <UiIcon name="loading" class="spinning" />
  </div>
  <div v-else-if="!store.authenticated" class="login-page">
    <div class="login-decoration"></div>
    <form class="login-card" @submit.prevent="login">
      <div class="login-brand">
        <BrandLogo />
        <span>SakuBot</span>
      </div>
      <h1>登录控制台</h1>
      <div class="field">
        <label for="admin-token">管理令牌</label>
        <SecretInput id="admin-token" v-model="token" />
      </div>
      <span v-if="failed" class="form-error" role="alert">登录失败</span>
      <SButton class="button primary full-width" :disabled="submitting || !token.trim()">
        <UiIcon v-if="submitting" name="loading" class="spinning" :size="17" />
        登录
        <UiIcon v-if="!submitting" name="arrow" :size="17" />
      </SButton>
    </form>
  </div>
  <AppShell v-else>
    <RouterView v-slot="{ Component, route }">
      <Transition name="s-page" mode="out-in">
        <div :key="route.path" class="route-surface"><component :is="Component" /></div>
      </Transition>
    </RouterView>
  </AppShell>
  <Transition name="toast">
    <div v-if="store.notice" class="toast-message" :class="{ error: store.notice.error }" role="status">
      <UiIcon :name="store.notice.error ? 'close' : 'complete'" :size="18" />
      {{ store.notice.text }}
    </div>
  </Transition>
</template>
