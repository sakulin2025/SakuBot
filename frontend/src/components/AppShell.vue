<script setup lang="ts">
import BrandLogo from './BrandLogo.vue'
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { buildNavigation } from '../navigation'
import type { NavItem } from '../navigation'
import { useConsole } from '../stores/console'
import UiIcon from './UiIcon.vue'
import PluginIcon from './PluginIcon.vue'
import ThemeSwitcher from './ThemeSwitcher.vue'
import { useConsoleConnection } from '../consoleState'
import TaskInbox from './TaskInbox.vue'
useConsoleConnection()
const store = useConsole()
const route = useRoute()
const navigation = computed(() => buildNavigation(store.pages))
const mobileOpen = ref(false)
function isActive(item: NavItem): boolean {
  return item.path === route.path || (typeof item.routeName === 'string' && item.routeName === route.name)
}
const currentGroup = computed(() => navigation.value.find((group) => group.items.some(isActive)))
const currentItem = computed(() => currentGroup.value?.items.find(isActive))
const arrangementSchedule = computed(() => store.status?.arrangement_schedule)
</script>
<template>
  <div class="app-layout">
    <SButton
      v-if="mobileOpen"
      class="sidebar-backdrop"
      aria-label="关闭导航"
      @click="mobileOpen = false"
    ></SButton>
    <aside class="sidebar" :class="{ 'mobile-open': mobileOpen }">
      <RouterLink to="/" class="brand" @click="mobileOpen = false">
        <BrandLogo />
        <span>SakuBot</span>
        <span class="version-tag">{{ store.status?.version }}</span>
      </RouterLink>
      <nav aria-label="主导航">
        <div v-for="group in navigation" :key="group.label" class="nav-group">
          <div class="nav-group-label">{{ group.label }}</div>
          <RouterLink
            v-for="item in group.items"
            :key="item.path"
            :to="item.path"
            class="nav-item"
            :class="{ active: isActive(item) }"
            @click="mobileOpen = false"
          >
            <PluginIcon v-if="item.iconUrl" class="nav-plugin-icon" :src="item.iconUrl" :fallback="item.icon" :size="18" />
            <UiIcon v-else :name="item.icon" :size="18" />
            <span>{{ item.label }}</span>
            <span v-if="item.path === '/activity' && store.pending" class="nav-count">
              {{ store.pending }}
            </span>
          </RouterLink>
        </div>
      </nav>
      <div class="sidebar-account">
        <ThemeSwitcher />
        <SButton class="icon-button" aria-label="退出登录" @click="store.logout()">
          <UiIcon name="logout" :size="17" />
        </SButton>
      </div>
    </aside>
    <div class="main-layout">
      <header class="topbar">
        <div class="breadcrumbs">
          <SButton class="icon-button mobile-menu" aria-label="导航" @click="mobileOpen = true">
            <UiIcon name="menu" />
          </SButton>
          <span>{{ currentGroup?.label }}</span>
          <UiIcon name="right" :size="13" />
          <strong>{{ currentItem?.label }}</strong>
        </div>
        <div class="topbar-actions">
          <label for="autonomous-planning">自主规划</label>
          <SSwitch
            id="autonomous-planning"
            label="自主规划"
            :model-value="arrangementSchedule?.enabled"
            :disabled="!arrangementSchedule"
            :loading="store.savingArrangementSchedule"
            @update:model-value="store.setArrangementScheduleEnabled"
          />
          <TaskInbox />
        </div>
      </header>
      <main class="main-content" :class="{ 'chat-content': route.path === '/chat', 'plugin-content': String(route.name || '').startsWith('extension:') }"><slot /></main>
    </div>
  </div>
</template>
<style scoped>
.main-layout { padding-top: var(--topbar-height); }
.topbar { position: fixed; top: 0; left: var(--sidebar-width); right: 0; z-index: 20; }
.topbar-actions { gap: 8px; font-size: 13px; white-space: nowrap; }
.sidebar-account > :deep(.theme-switcher) { flex: 1; flex-direction: row; }
.topbar .mobile-menu { display: none; }
.main-content:not(.chat-content):not(.plugin-content) { padding-bottom: 96px; }
.main-content.chat-content, .main-content.plugin-content { height: calc(100dvh - var(--topbar-height)); max-width: none; width: 100%; padding: 0; }
.chat-content :deep(.route-surface) { height: 100%; }
.plugin-content :deep(.route-surface), .plugin-content :deep(.plugin-frame) { height: 100%; min-height: 0; }
@media (max-width: 700px) {
  .topbar { left: 0; }
  .topbar .mobile-menu { display: inline-flex; }
}
</style>
