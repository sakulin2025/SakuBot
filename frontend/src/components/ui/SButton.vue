<script setup lang="ts">
import { computed, ref, useAttrs } from 'vue'
import UiIcon from '../UiIcon.vue'
defineOptions({ inheritAttrs: false })
const props = withDefaults(
  defineProps<{
    variant?: 'default' | 'primary' | 'danger' | 'text'
    loading?: boolean
    disabled?: boolean
    size?: 'small' | 'default'
    icon?: string
  }>(),
  { variant: 'default', size: 'default' },
)
const attrs = useAttrs()
const pressed = ref(false)
const plain = computed(
  () => (Boolean(attrs.class) && !/(^|\s)button(\s|$)/.test(String(attrs.class))) || props.variant === 'text',
)
</script>
<template>
  <button
    v-bind="attrs"
    :disabled="disabled || loading"
    :aria-busy="loading || undefined"
    :class="[
      's-button',
      {
        button: !plain,
        primary: variant === 'primary',
        danger: variant === 'danger',
        'text-button': variant === 'text',
        compact: size === 'small',
        'is-pressed': pressed,
        'is-loading': loading,
      },
    ]"
    @pointerdown="pressed = true"
    @pointerup="pressed = false"
    @pointerleave="pressed = false"
    @blur="pressed = false"
  >
    <UiIcon
      v-if="loading || icon"
      :name="loading ? 'loading' : icon!"
      :size="16"
      :class="{ spinning: loading }"
    />
    <slot :loading="loading" />
  </button>
</template>

<style>
.button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 9px 15px;
  min-height: 36px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  border-radius: var(--s-control-radius);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  box-shadow: var(--shadow);
  transition:
    background 0.15s,
    border-color 0.15s;
}
.button:hover {
  background: var(--surface-hover);
  border-color: var(--control-border);
}
.button.primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-contrast);
  box-shadow: none;
}
.button.primary:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.button.compact {
  padding: 7px 11px;
  min-height: 32px;
  font-size: 10px;
}
.button.danger-soft {
  background: var(--negative-soft);
  color: var(--negative);
  border-color: var(--negative-border);
}
.button.danger {
  background: var(--negative);
  color: var(--negative-contrast);
  border-color: var(--negative);
}
.button.danger:hover:not(:disabled) {
  background: var(--negative-hover);
  border-color: var(--negative-hover);
}
.button-count {
  font-size: 10px;
  padding: 0 5px;
  border-radius: 4px;
  background: var(--surface-alt);
}
.icon-button {
  width: 31px;
  height: 31px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--muted);
  transition: background 0.15s;
}
.icon-button:hover {
  background: var(--accent-soft);
  color: var(--ink);
}
.text-button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: transparent;
  border: 0;
  padding: 3px 0;
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}
.text-button:hover {
  color: var(--accent);
}
.s-button {
  position: relative;
  transition:
    background var(--s-motion),
    border-color var(--s-motion),
    box-shadow var(--s-motion),
    transform var(--s-motion);
  white-space: nowrap;
  isolation: isolate;
}
.s-button.is-pressed:not(:disabled) {
  transform: translateY(1px) scale(0.975);
}
.s-button.is-loading {
  cursor: progress;
}
.s-button:focus-visible {
  outline: 0;
  box-shadow: var(--s-ring);
}
</style>
