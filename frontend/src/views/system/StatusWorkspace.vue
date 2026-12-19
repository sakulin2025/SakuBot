<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AffectView from '../AffectView.vue'
import StatesView from './states/App.vue'

const route = useRoute()
const router = useRouter()
const tabs = [
  { value: 'states', label: '系统状态' },
  { value: 'affect', label: '内在状态' },
]
const tab = computed({
  get: () => route.query.tab === 'affect' ? 'affect' : 'states',
  set: value => { void router.push({ query: { ...route.query, tab: value } }) },
})
</script>

<template>
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <AffectView v-if="tab === 'affect'" />
    <StatesView v-else />
  </STabs>
</template>
