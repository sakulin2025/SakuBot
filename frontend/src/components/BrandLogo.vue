<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 34 })
</script>

<template>
  <img class="brand-logo" src="/icons/sakubot.svg" alt="" :width="size" :height="size" />
</template>

<style scoped>
.brand-logo {
  display: block;
  flex: none;
}
</style>
