<script setup lang="ts">
import SInput from './SInput.vue'
defineProps<{ id: string }>()
const start = defineModel<string>('start', { required: true })
const end = defineModel<string>('end', { required: true })
</script>
<template>
  <div class="setting-range">
    <SInput :id="id + '-start'" v-model="start" type="time" aria-label="开始时间" required />
    <span aria-hidden="true">至</span>
    <SInput :id="id + '-end'" v-model="end" type="time" aria-label="结束时间" :aria-invalid="!!end && end <= start" required />
  </div>
</template>
