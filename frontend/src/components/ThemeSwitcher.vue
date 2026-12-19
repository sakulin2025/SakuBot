<script setup lang="ts">
import { useId } from 'vue'
import { setTheme, themePreference, type ThemePreference } from '../theme'
import UiIcon from './UiIcon.vue'

defineProps<{ labeled?: boolean }>()

const name = useId()
const choices: { value: ThemePreference; label: string; icon: string }[] = [
  { value: 'light', label: '浅色', icon: 'sun' },
  { value: 'system', label: '跟随系统', icon: 'monitor' },
  { value: 'dark', label: '深色', icon: 'moon' },
]
</script>

<template>
  <div class="theme-switcher" role="radiogroup" :aria-label="labeled ? '外观模式' : '快速切换主题'">
    <label v-for="choice in choices" :key="choice.value" class="theme-choice" :title="choice.label">
      <input
        type="radio"
        :name="name"
        :value="choice.value"
        :checked="themePreference === choice.value"
        :aria-label="choice.label"
        @change="setTheme(choice.value)"
      />
      <span class="theme-option">
        <UiIcon :name="choice.icon" :size="16" />
        <span v-if="labeled">{{ choice.label }}</span>
      </span>
    </label>
  </div>
</template>

<style scoped>
.theme-switcher {
  display: inline-flex;
  width: fit-content;
  max-width: 100%;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--border);
  border-radius: var(--s-control-radius);
  background: var(--canvas);
}
.theme-choice {
  position: relative;
  flex: 1;
  cursor: pointer;
}
.theme-choice input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}
.theme-option {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 30px;
  padding-inline: 8px;
  border-radius: 5px;
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
  transition: color var(--s-motion), background var(--s-motion);
}
.theme-choice:hover .theme-option { color: var(--ink); }
.theme-choice input:checked + .theme-option {
  color: var(--accent);
  background: var(--accent-soft);
}
.theme-choice input:focus-visible + .theme-option {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}
</style>
