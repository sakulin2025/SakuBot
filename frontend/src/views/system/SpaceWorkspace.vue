<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import EndpointsView from './apis/App.vue'
import WorkspaceView from './workspace/App.vue'

const route = useRoute()
const router = useRouter()
const tabs = [
  { value: 'workspace', label: '工作空间' },
  { value: 'endpoints', label: '对外端点' },
]
const tab = computed({
  get: () => route.query.tab === 'endpoints' ? 'endpoints' : 'workspace',
  set: (value) => { void router.push({ query: { ...route.query, tab: value } }) },
})
</script>

<template>
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <EndpointsView v-if="tab === 'endpoints'" />
    <WorkspaceView v-else />
  </STabs>
</template>
