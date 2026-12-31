<script setup lang="ts">
import { computed, inject } from 'vue'
import UiIcon from '../UiIcon.vue'
import { formKey } from './form'
const props = defineProps<{
  label?: string
  description?: string
  icon?: string
  labelId?: string
  for?: string
  prop?: string
  error?: string
  required?: boolean
}>()
const form = inject(formKey, undefined)
const error = computed(() => props.error || (props.prop ? form?.errors[props.prop] : '') || '')
</script>
<template>
  <div class="field s-form-item" :class="{ 'has-error': !!error }">
    <UiIcon v-if="icon" class="setting-icon" :name="icon" :size="18" />
    <div class="setting-copy">
      <label :id="labelId" :for="props.for">
        <slot name="label">{{ label }}</slot>
        <span v-if="required" class="s-required">*</span>
      </label>
      <small v-if="description || $slots.description"><slot name="description">{{ description }}</slot></small>
    </div>
    <div class="setting-control"><slot /></div>
    <Transition name="s-error">
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    </Transition>
  </div>
</template>

<style>
@import './settings.css';
.field {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  position: relative;
}
.field > label {
  font-size: 11px;
  font-weight: 550;
  color: var(--muted);
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 17px;
}
.field-state {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--muted);
  font-size: 9px;
  font-weight: 400;
}
.s-form-item {
  position: relative;
}
.s-form-item.has-error .s-input,
.s-form-item.has-error .s-select {
  border-color: var(--negative);
}
.s-required {
  color: var(--negative);
  margin-left: 4px;
}
.s-error-enter-active,
.s-error-leave-active {
  transition:
    opacity 0.16s ease,
    transform 0.16s ease;
}
.s-error-enter-from,
.s-error-leave-to {
  opacity: 0;
  transform: translateY(-3px);
}

.form-error {
  color: var(--negative);
  font-size: 11px;
  margin-top: -14px;
}
</style>
