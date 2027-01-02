<script setup lang="ts">
import ManagedStamp from '../components/ManagedStamp.vue'
import PluginWorkbench from '../plugin-sdk/PluginWorkbench.vue'
import { useConsole } from '../stores/console'
import { useRouter } from 'vue-router'
const store = useConsole()
const router = useRouter()
</script>
<template>
  <PluginWorkbench
    endpoint="mcp"
    :poll-interval="4000"
    :notify="store.toast"
    :navigate="(path) => router.push(path)"
  >
    <template #cell-ownership="{ row }">
      <ManagedStamp v-if="row.managed_by" :owner="row.managed_by" />
      <span v-else>手动</span>
    </template>
  </PluginWorkbench>
</template>
