<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import UiIcon from './UiIcon.vue'
const props = withDefaults(defineProps<{ open: boolean; title: string; wide?: boolean }>(), { wide: false })
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const titleId = useId()
let closing: ReturnType<typeof setTimeout> | undefined
watch(
  () => props.open,
  async (value) => {
    await nextTick()
    clearTimeout(closing)
    if (value) {
      dialog.value?.classList.remove('is-leaving')
      if (!dialog.value?.open) dialog.value?.showModal()
    } else if (dialog.value?.open) {
      dialog.value.classList.add('is-leaving')
      closing = setTimeout(() => dialog.value?.close(), 150)
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  clearTimeout(closing)
  dialog.value?.close()
})
</script>
<template>
  <dialog ref="dialog" class="modal" :class="{ wide }" :aria-labelledby="titleId" closedby="none" @cancel.prevent>
    <div class="modal-header">
      <h2 :id="titleId">{{ title }}</h2>
      <SButton class="icon-button" type="button" aria-label="关闭" @click="emit('close')">
        <UiIcon name="close" />
      </SButton>
    </div>
    <div class="modal-content"><slot /></div>
    <div v-if="$slots.footer || $slots['footer-left']" class="modal-footer">
      <div v-if="$slots['footer-left']" class="modal-footer-left"><slot name="footer-left" /></div>
      <div v-if="$slots.footer" class="modal-footer-actions"><slot name="footer" /></div>
    </div>
  </dialog>
</template>

<style>
.modal {
  width: min(570px, calc(100vw - 32px));
  border: 1px solid var(--accent-border);
  border-radius: 13px;
  padding: 0;
  background: var(--surface);
  color: var(--ink);
  max-height: 88vh;
  box-shadow: 0 25px 100px var(--focus-ring);
}
.modal.wide {
  width: min(870px, calc(100vw - 32px));
}
.modal::backdrop {
  background: var(--overlay);
  backdrop-filter: blur(4px);
}
.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
  padding: 21px 25px;
  border-bottom: 1px solid var(--border);
}
.modal-header h2 {
  font-size: 15px;
}
.modal-content {
  flex: 1 1 auto;
  min-height: 0;
  padding: 25px;
  overflow: auto;
  overscroll-behavior: contain;
}
.modal-footer {
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
  gap: 10px;
  padding: 17px 25px;
  flex-wrap: wrap;
}
.modal-footer-left {
  display: flex;
  align-items: center;
  gap: 8px;
}
.modal-footer-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
}
@media (max-width: 700px) {
  .modal-header {
    padding: 19px 20px;
  }
  .modal-content {
    padding: 21px 20px;
  }
  .modal-footer {
    padding: 15px 20px;
  }
}
.modal[open] {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  animation: s-dialog-in 0.22s cubic-bezier(0.2, 0.9, 0.2, 1);
}
.modal[open]::backdrop {
  animation: s-backdrop-in 0.2s ease;
  background: var(--overlay);
  backdrop-filter: blur(4px);
}
.modal.is-leaving {
  animation: s-dialog-out 0.15s ease forwards;
}
.modal.is-leaving::backdrop {
  animation: s-backdrop-out 0.15s ease forwards;
}
@keyframes s-dialog-in {
  from {
    opacity: 0;
    transform: translateY(16px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}
@keyframes s-dialog-out {
  to {
    opacity: 0;
    transform: translateY(8px) scale(0.99);
  }
}
@keyframes s-backdrop-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
@keyframes s-backdrop-out {
  to {
    opacity: 0;
  }
}
html:has(dialog[open]) {
  overflow: hidden;
}
.modal {
  border: 1px solid var(--accent-border);
  border-radius: 16px;
  box-shadow: 0 24px 80px var(--shadow-color);
}
.modal-header {
  background: var(--accent-soft);
}
.modal-footer {
  background: var(--accent-soft);
}
[data-theme='dark'] .modal-header,
[data-theme='dark'] .modal-footer {
  background: var(--surface-alt);
}
.plugin-document .modal {
  max-height: 94vh;
}
</style>
