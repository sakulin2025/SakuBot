<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AgentsView from './AgentsView.vue'
import PersonasView from './PersonasView.vue'
const route = useRoute(), router = useRouter()
const tab = computed({
  get: () => route.query.tab === 'personas' ? 'personas' : 'agents',
  set: value => { void router.push({ path: '/agents', query: { ...route.query, tab: value } }) },
})
const tabs = [{value:'personas',label:'人格'}, {value:'agents',label:'智能体列表'}]
</script>
<template>
  <SPageHeader title="智能体" />
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <Transition name="s-page" mode="out-in">
      <div :key="tab">
        <PersonasView v-if="tab === 'personas'" embedded />
        <AgentsView v-else embedded />
      </div>
    </Transition>
  </STabs>
</template>
