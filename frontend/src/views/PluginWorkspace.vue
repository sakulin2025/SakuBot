<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PluginsView from './PluginsView.vue'
import MarketplaceView from './MarketplaceView.vue'
import SkillsView from './SkillsView.vue'
import FunctionsView from './FunctionsView.vue'
import MCPView from './MCPView.vue'
const route = useRoute(), router = useRouter()
const tabs = [
  {value:'plugins',label:'插件'},
  {value:'marketplace',label:'插件市场'},
  {value:'skills',label:'技能'},
  {value:'functions',label:'函数'},
  {value:'mcp',label:'MCP'},
]
const tab = computed({
  get: () => tabs.some(item => item.value === route.query.tab) ? String(route.query.tab) : 'plugins',
  set: value => { void router.push({path:'/plugins',query:{...route.query,tab:value}}) },
})
</script>
<template>
  <SPageHeader title="插件与工具" />
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <Transition name="s-page" mode="out-in">
      <div :key="tab">
        <PluginsView v-if="tab === 'plugins'" />
        <MarketplaceView v-else-if="tab === 'marketplace'" />
        <SkillsView v-else-if="tab === 'skills'" />
        <FunctionsView v-else-if="tab === 'functions'" embedded />
        <MCPView v-else />
      </div>
    </Transition>
  </STabs>
</template>
