<script setup lang="ts">
import { computed } from 'vue'
import { Lock } from '@lucide/vue'
import { useConsole } from '../stores/console'
import PluginIcon from './PluginIcon.vue'

const props = defineProps<{ owner: string }>()
const store = useConsole()
const plugin = computed(() => store.plugins.find((item) => item.name === props.owner))
const label = computed(() => plugin.value?.label || props.owner || '核心')
</script>

<template>
  <span class="managed-stamp" role="img" :aria-label="label + ' 自管理'" :title="label + ' 自管理'">
    <PluginIcon :plugin="plugin || {}" small />
    <span>{{ label }}</span>
    <Lock :size="12" aria-hidden="true" />
  </span>
</template>

<style scoped>
.managed-stamp {
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  line-height: 20px;
  white-space: nowrap;
}
.managed-stamp > svg { color: var(--accent); }
</style>
