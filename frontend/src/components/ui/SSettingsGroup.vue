<script setup lang="ts">
import SCard from './SCard.vue'
defineOptions({ inheritAttrs: false })
defineProps<{ title?: string; loading?: boolean }>()
</script>
<template>
  <section class="s-settings-group">
    <header v-if="title || $slots.actions">
      <h2>{{ title }}</h2>
      <slot name="actions" />
    </header>
    <SCard v-bind="$attrs" :loading="loading"><slot /></SCard>
  </section>
</template>
<style>
.s-settings-group {
  min-width: 0;
}
.s-settings-group > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 6px 4px 9px;
}
.s-settings-group > header h2 {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
  font-weight: 600;
}
.s-settings-group > .s-card {
  box-shadow: none;
}
.s-settings-group .s-card :is(.form-body, .memory-fields, .settings-fields) {
  padding: 0 18px;
  gap: 0;
  grid-template-columns: minmax(0, 1fr);
}
.s-settings-group
  :is(.form-body, .memory-fields, .settings-fields)
  > :where(:not(.s-form-item, fieldset, .form-row)) {
  margin-block: 12px;
}
</style>
