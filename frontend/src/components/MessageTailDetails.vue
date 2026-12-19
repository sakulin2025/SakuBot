<script setup lang="ts">
import type { MessageTailDecision } from '../types'
import UiBadge from './UiBadge.vue'

defineProps<{ tail?: MessageTailDecision | null }>()
const categoryLabels: Record<string, string> = {
  sent: '已发送', partial: '部分省略', unchanged: '全部未变化 · 本轮忽略', missing: '本轮无资料',
}
const fieldLabels: Record<string, string> = {
  sent: '已发送', unchanged: '未变化 · 本轮忽略', missing: '本轮缺失',
}
const reasonLabels: Record<string, string> = { added: '新增或重新出现', changed: '字段变化', restored: '压缩后恢复完整资料' }
</script>

<template>
  <section class="message-tail-details">
    <div class="tail-heading">
      <strong>{{ tail?.restored ? '分类恢复' : '尾随分类' }}</strong>
      <span v-if="tail" class="subtle">比较基准：{{ tail.baseline || '无 · 全量提供' }}</span>
      <span v-else class="subtle">未记录分类信息</span>
    </div>
    <article v-for="category in tail?.categories || []" :key="category.name" class="tail-category">
      <div class="tail-heading">
        <code>{{ category.name }}</code>
        <span class="subtle">{{ category.source === 'framework' ? '框架自动' : category.source || '未记录生成来源' }}</span>
        <UiBadge :status="category.status" :label="category.status === 'unchanged' && category.reason === 'missing' ? '缺失项已省略 · 本轮忽略' : categoryLabels[category.status]" />
      </div>
      <div v-if="category.fields.length" class="tail-table-wrap">
        <table class="tail-table">
          <thead><tr><th>字段</th><th>完整值</th><th>本轮处理</th></tr></thead>
          <tbody>
            <tr v-for="field in category.fields" :key="field.key">
              <td>{{ field.label }}<span class="tail-key subtle">{{ field.key }}</span></td>
              <td class="tail-value" :title="field.identity ? '比较身份：' + field.identity : ''">{{ field.value ?? '—' }}</td>
              <td :title="reasonLabels[field.reason] || ''">{{ fieldLabels[field.status] }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </article>
  </section>
</template>

<style scoped>
.message-tail-details { display: grid; gap: 10px; margin-top: 14px; min-width: 0; }
.tail-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
.tail-category { display: grid; gap: 8px; border-top: 1px solid var(--border); padding-top: 10px; min-width: 0; }
.tail-table-wrap { overflow-x: auto; }
.tail-table { border-collapse: collapse; width: 100%; font-size: 13px; }
.tail-table th, .tail-table td { text-align: left; vertical-align: top; padding: 7px 9px; border-bottom: 1px solid var(--border); }
.tail-table th { color: var(--muted); font-weight: 500; }
.tail-table td:first-child, .tail-table td:last-child { white-space: nowrap; }
.tail-value { white-space: pre-wrap; overflow-wrap: anywhere; min-width: 100px; }
.tail-key { display: block; font-size: 11px; }
</style>
