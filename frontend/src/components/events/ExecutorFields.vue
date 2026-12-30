<script setup lang="ts">
import { computed } from 'vue'
import Parameters from './Parameters.vue'
import type { Executor, ScriptOption } from './types'
const props = defineProps<{ value: Executor; scripts: ScriptOption[]; disabled?: boolean; hideEnabled?: boolean }>()
const script = computed(() => props.scripts.find(row => row.id === props.value.script_id))
function changeScript(id: unknown) {
  props.value.script_id = String(id)
  props.value.params = Object.fromEntries(Object.entries(script.value?.parameters?.properties || {}).filter(([, value]: any) => value.default !== undefined).map(([key, value]: any) => [key, value.default]))
}
</script>
<template>
  <div class="executor-fields">
    <SFormItem label="动作名称"><SInput v-model="value.name" :disabled="disabled" placeholder="自动命名" /></SFormItem>
    <SFormItem label="执行器"><SSelect v-model="value.target_kind" :disabled="disabled"><option value="wake">唤醒主智能体</option><option value="script">运行脚本</option></SSelect></SFormItem>
    <template v-if="value.target_kind === 'wake'">
      <SFormItem label="任务正文"><STextarea v-model="value.prompt" :disabled="disabled" :rows="4" required maxlength="50000" /></SFormItem>
      <label class="wake-delivery">
        <SSwitch v-model="value.send_result_to_source" :disabled="disabled" label="打扰主人" />
        打扰主人
      </label>
    </template>
    <template v-else>
      <SFormItem label="脚本"><SSelect :model-value="value.script_id || ''" :disabled="disabled" required @update:model-value="changeScript"><option value="">选择脚本</option><option v-if="value.script_id && !script" :value="value.script_id">{{ value.script_id }} · 不可用</option><option v-for="row in scripts" :key="row.id" :value="row.id">{{ row.name }}{{ row.enabled ? '' : ' · 已停用' }}</option></SSelect></SFormItem>
      <Parameters v-if="script" :schema="script.parameters" :model-value="value.params || {}" :disabled="disabled" @update:model-value="value.params = $event" />
    </template>
    <SFormItem v-if="!hideEnabled" label="启用动作"><SSwitch v-model="value.enabled" :disabled="disabled" label="启用此动作" /></SFormItem>
    <details class="executor-advanced"><summary>高级配置</summary>
      <SFormItem v-if="value.target_kind === 'wake'" label="附加资料"><STextarea v-model="value.wake_details" :disabled="disabled" :rows="3" maxlength="30000" /></SFormItem>
      <template v-else><SFormItem label="失败处理"><SSelect v-model="value.on_failure" :disabled="disabled"><option value="none">仅记录</option><option value="wake">唤醒主智能体</option><option value="notify">直接通知</option></SSelect></SFormItem>
        <template v-if="value.on_failure && value.on_failure !== 'none'"><SFormItem label="连续失败次数"><SInput v-model.number="value.failure_threshold" :disabled="disabled" type="number" min="1" max="100" required /></SFormItem><SFormItem label="通知冷却（秒）"><SInput v-model.number="value.cooldown_seconds" :disabled="disabled" type="number" min="30" max="2592000" required /></SFormItem></template>
        <SFormItem v-if="value.on_failure && value.on_failure !== 'none'" label="发送到主对话源"><SSwitch v-model="value.send_result_to_source" :disabled="disabled" label="发送到主对话源" /></SFormItem>
      </template>
    </details>
  </div>
</template>
<style scoped>
.executor-fields{display:grid;gap:10px}
.wake-delivery{display:inline-flex;align-items:center;justify-self:start;gap:8px;font-size:13px;cursor:pointer}
.executor-advanced{color:var(--ink)}
.executor-advanced summary{cursor:pointer;color:var(--muted);font-size:12px;margin-bottom:12px}
</style>
