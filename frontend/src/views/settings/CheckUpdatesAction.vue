<script setup lang="ts">
import { useConsole } from '../../stores/console'

const store = useConsole()
</script>

<template>
  <SFormItem icon="refresh" label="检查更新">
    <SButton
      type="button"
      :loading="store.checkingUpdates"
      :disabled="store.checkingUpdates"
      @click="store.checkUpdates()"
    >
      检查
    </SButton>
  </SFormItem>
</template>
