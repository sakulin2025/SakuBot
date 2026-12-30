<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { MarketplaceSource } from '../types'
import UiModal from './UiModal.vue'

const props = defineProps<{ open: boolean; sources: MarketplaceSource[] }>()
const emit = defineEmits<{ close: [] }>()
const available = computed(() => props.sources.filter((source) => source.enabled && source.submit_pr_url))
const selected = ref('')
const target = computed(() => available.value.find((source) => source.id === selected.value))
watch(() => props.open, (open) => {
  if (open) selected.value = available.value[0]?.id || ''
})
</script>

<template>
  <UiModal :open="open" title="提交插件源码" @close="emit('close')">
    <SFormItem v-if="available.length" label="目标市场源">
      <SSelect v-model="selected">
        <option v-for="source in available" :key="source.id" :value="source.id">{{ source.name }}</option>
      </SSelect>
    </SFormItem>
    <span v-else>暂无可提交的市场源</span>
    <template #footer>
      <SButton @click="emit('close')">关闭</SButton>
      <a v-if="target" class="button primary" :href="target.submit_pr_url" target="_blank" rel="noopener noreferrer">查看提交指南</a>
    </template>
  </UiModal>
</template>
