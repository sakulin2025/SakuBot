<script setup lang="ts">
import { computed } from 'vue'
import type { RequestMessageOrigin, RequestPrefixComparison } from '../types'
import UiBadge from './UiBadge.vue'

const props = defineProps<{ comparison: RequestPrefixComparison }>()
const baselines: Record<RequestPrefixComparison['baseline'], string> = {
  same_wake: '本轮上一请求',
  previous_wake: '上次唤醒的最后请求',
  source_agent: '来源智能体的最后请求',
  none: '暂无比较基准',
}
const sources: Record<string, string> = {
  persona: '系统提示',
  capabilities: '插件能力',
  summary: '历史摘要',
  wake: '唤醒任务',
  tool: '工具结果',
}
const differenceLabel = computed(() => {
  const difference = props.comparison.difference
  if (!difference) return '消息一致'
  if (!difference.previous) return '首条追加'
  if (!difference.current) return '首条省略'
  return '消息首处差异'
})
const origin = (value: RequestMessageOrigin) => {
  const source = value.source.startsWith('event:') ? '事件 #' + value.source.slice(6) : sources[value.source] ?? value.source
  return [value.role, source].filter(Boolean).join(' · ')
}
</script>

<template>
  <div class="prefix-diagnostic">
    <div class="prefix-statuses">
      <UiBadge :label="baselines[comparison.baseline]" />
      <UiBadge v-if="comparison.model_changed" status="warning" label="模型已变更" />
      <UiBadge v-if="comparison.tools_changed" status="warning" label="工具定义已变更" />
      <UiBadge v-if="comparison.parameters_changed" status="warning" label="请求参数已变更" />
    </div>
    <dl class="prefix-fields">
      <div v-if="comparison.prompt_version">
        <dt>系统提示版本</dt>
        <dd class="mono" :title="comparison.prompt_version">{{ comparison.prompt_version.slice(0, 12) }}</dd>
      </div>
      <div v-if="comparison.shared_messages !== undefined">
        <dt>相同前缀</dt>
        <dd>{{ comparison.shared_messages }} 条消息</dd>
      </div>
      <div v-if="comparison.shared_messages !== undefined">
        <dt>消息变化</dt>
        <dd>{{ differenceLabel }}<template v-if="comparison.difference"> · #{{ comparison.difference.index }}</template></dd>
      </div>
      <div v-if="comparison.difference?.previous">
        <dt>上一请求</dt>
        <dd>{{ origin(comparison.difference.previous) }}</dd>
      </div>
      <div v-if="comparison.difference?.current">
        <dt>当前请求</dt>
        <dd>{{ origin(comparison.difference.current) }}</dd>
      </div>
    </dl>
  </div>
</template>

<style scoped>
.prefix-diagnostic { display: grid; gap: 10px; min-width: 0; }
.prefix-statuses { display: flex; flex-wrap: wrap; gap: 6px; }
.prefix-fields { display: grid; gap: 6px; margin: 0; }
.prefix-fields > div { display: grid; grid-template-columns: minmax(92px, 132px) minmax(0, 1fr); gap: 10px; }
.prefix-fields dt { color: var(--text-muted); font-size: 12px; }
.prefix-fields dd { margin: 0; overflow-wrap: anywhere; font-size: 13px; }
</style>
