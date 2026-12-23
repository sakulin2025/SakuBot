<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import EndpointsView from './apis/App.vue'
import ScriptsView from './scripts/App.vue'
import StatesView from './states/App.vue'
import WorkspaceView from './workspace/App.vue'

const route = useRoute()
const router = useRouter()
const tabs = [
  { value: 'workspace', label: '工作空间' },
  { value: 'endpoints', label: '对外端点' },
  { value: 'states', label: '状态表', separatorBefore: true },
  { value: 'programs', label: '程序', separatorBefore: true },
  { value: 'bindings', label: '触发绑定' },
  { value: 'runs', label: '执行记录' },
]
const tab = computed({
  get: () => tabs.find(item => item.value === route.query.tab)?.value ?? 'workspace',
  set: (value) => {
    void router.push({ query: { ...route.query, tab: value, binding: undefined, source: undefined } })
  },
})
const scriptTab = computed(() => {
  const value = tab.value
  if (value === 'programs' || value === 'bindings' || value === 'runs') return value
})
</script>

<template>
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <EndpointsView v-if="tab === 'endpoints'" />
    <StatesView v-else-if="tab === 'states'" />
    <ScriptsView v-else-if="scriptTab" :tab="scriptTab" :key="JSON.stringify([route.query.binding, route.query.source])"
      @run-queued="tab = 'runs'" />
    <WorkspaceView v-else />
  </STabs>
</template>
