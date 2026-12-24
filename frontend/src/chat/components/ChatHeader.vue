<script setup lang="ts">
import { computed } from 'vue'
import {
  DropdownMenuContent,
  DropdownMenuPortal,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuRoot,
  DropdownMenuTrigger,
} from 'reka-ui'
import {
  Gauge,
  LayoutDashboard,
  Monitor,
  Moon,
  Sun,
} from '@lucide/vue'
import { useChatStore } from '../store'
import { setTheme, themePreference, type ThemePreference } from '../../theme'

const store = useChatStore()

const contextText = computed(() => {
  const usage = store.contextUsage
  if (!usage || typeof usage.percent !== 'number' || !Number.isFinite(usage.percent)) return '—'
  return `${Number(usage.percent.toPrecision(2))}%`
})
const themeIcon = computed(() => {
  if (themePreference.value === 'dark') return Moon
  if (themePreference.value === 'light') return Sun
  return Monitor
})

function changeTheme(value: unknown) {
  if (value === 'light' || value === 'dark' || value === 'system') setTheme(value as ThemePreference)
}
</script>

<template>
  <header class="chat-header">
    <div class="chat-header-inner">
      <a class="chat-brand" href="/chat" aria-label="SakuBot 主对话">
        <span class="chat-brand-logo" aria-hidden="true">
          <svg width="21" height="21" viewBox="0 0 32 32" fill="none">
            <path
              d="M24 8H13a5 5 0 000 10h6a4 4 0 010 8H8"
              stroke="currentColor"
              stroke-width="3.4"
              stroke-linecap="round"
            />
          </svg>
        </span>
        <span class="chat-brand-name">SakuBot</span>
      </a>

      <div class="chat-header-spacer"></div>

      <div class="chat-header-status">
        <span class="status-pill" :title="store.contextUsage?.estimated ? '主对话上下文占用（估算）' : '主对话上下文占用'">
          <Gauge :size="14" />
          <span>{{ contextText }}</span>
        </span>

        <DropdownMenuRoot>
          <DropdownMenuTrigger as-child>
            <button type="button" class="header-icon-button" title="切换外观" aria-label="切换外观">
              <component :is="themeIcon" :size="17" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuPortal>
            <DropdownMenuContent class="menu-content" align="end" :side-offset="8">
              <DropdownMenuRadioGroup :model-value="themePreference" @update:model-value="changeTheme">
                <DropdownMenuRadioItem class="menu-item" value="light">
                  <Sun :size="15" /> 浅色
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem class="menu-item" value="system">
                  <Monitor :size="15" /> 跟随系统
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem class="menu-item" value="dark">
                  <Moon :size="15" /> 深色
                </DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenuPortal>
        </DropdownMenuRoot>

        <a href="/" class="header-link" title="返回控制台">
          <LayoutDashboard :size="16" />
          <span class="hide-sm">控制台</span>
        </a>
      </div>
    </div>
  </header>
</template>
