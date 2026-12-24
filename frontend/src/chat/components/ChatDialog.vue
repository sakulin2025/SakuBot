<script setup lang="ts">
import { DialogClose, DialogContent, DialogDescription, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import { X } from '@lucide/vue'

const props = withDefaults(defineProps<{ open: boolean; title: string; wide?: boolean; description?: string }>(), {
  wide: false,
  description: '对话框内容',
})
const emit = defineEmits<{ close: [] }>()

function updateOpen(value: boolean) {
  if (!value) emit('close')
}
</script>

<template>
  <DialogRoot :open="props.open" @update:open="updateOpen">
    <DialogPortal>
      <DialogOverlay class="dialog-overlay" />
      <DialogContent class="dialog-content" :class="{ 'is-wide': props.wide }">
        <div class="dialog-head">
          <DialogTitle class="dialog-title">{{ props.title }}</DialogTitle>
          <DialogDescription class="sr-only">{{ props.description }}</DialogDescription>
          <DialogClose as-child>
            <button type="button" class="icon-action" aria-label="关闭">
              <X :size="17" />
            </button>
          </DialogClose>
        </div>
        <div class="dialog-body"><slot /></div>
        <div v-if="$slots.footer" class="dialog-foot"><slot name="footer" /></div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
