<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import ExecutorFields from './ExecutorFields.vue'
import { newExecutor, editBinding, type Binding, type BindingChange, type ScriptOption } from './types'
const changes = defineModel<BindingChange[]>({ required: true })
const props = defineProps<{ bindings: Binding[]; wildcardBindings?: Binding[]; disabled?: boolean }>()
const scripts = ref<ScriptOption[]>([]), error = ref(''), loading = ref(true)
const router = useRouter()
let alive = true
changes.value = props.bindings.map(editBinding)
function remove(index: number) {
  const row = changes.value[index]!
  if (row.id) row.action = 'delete'
  else changes.value.splice(index, 1)
}
onMounted(async () => {
  try { const result = await api<{scripts: ScriptOption[]}>('system/scripts/binding-options'); if (alive) scripts.value = result.scripts }
  catch (e) { if (alive) error.value = e instanceof Error ? e.message : '执行器目录加载失败' }
  finally { if (alive) loading.value = false }
})
onUnmounted(() => { alive = false })
</script>
<template>
  <section class="source-bindings">
    <div class="binding-heading"><strong>绑定执行器</strong><SButton type="button" :disabled="disabled || loading" @click="changes.push({action:'save', ...newExecutor()})">新增动作</SButton></div>
    <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    <div v-if="!changes.some(row => row.action !== 'delete')" class="empty-bindings">{{ loading ? '加载中' : '未绑定' }}</div>
    <template v-for="(row,index) in changes" :key="row.id || 'new-' + index">
      <div v-if="row.action !== 'delete'" class="binding-card">
        <div class="binding-card-actions">
          <label class="binding-enabled">
            <SSwitch v-model="row.enabled" :disabled="disabled" label="启用动作" />
            启用动作
          </label>
          <SButton type="button" :disabled="disabled" @click="remove(index)">移除动作</SButton>
        </div>
        <ExecutorFields :value="row" :scripts="scripts" :disabled="disabled" hide-enabled />
      </div>
      <div v-else class="removed-binding"><span>{{ row.name || '绑定' }} · 待移除</span><SButton type="button" :disabled="disabled" @click="row.action = 'save'">撤销</SButton></div>
    </template>
    <div v-if="wildcardBindings?.length" class="wildcard-bindings"><strong>通配绑定</strong><div v-for="row in wildcardBindings" :key="row.id" class="wildcard-row"><div>{{ row.name }}<span>{{ row.source }} · {{ row.enabled === false ? '已停用' : '已启用' }}</span></div><SButton type="button" @click="router.push({name:'system:space',query:{tab:'bindings',binding:row.id}})">前往管理</SButton></div></div>
  </section>
</template>
<style scoped>
.source-bindings{display:grid;gap:12px;border-top:1px solid var(--border);padding-top:18px;margin-top:16px}.binding-heading,.binding-card-actions,.removed-binding,.wildcard-row{display:flex;align-items:center;justify-content:space-between;gap:12px}.binding-card{border:1px solid var(--border);border-radius:10px;padding:14px}.binding-card-actions{margin-bottom:14px}
.binding-enabled{display:inline-flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;white-space:nowrap}
.empty-bindings,.removed-binding{font-size:12px;color:var(--muted)}.wildcard-bindings{display:grid;gap:10px;font-size:12px}.wildcard-row span{display:block;color:var(--muted);font-size:11px;margin-top:4px}
</style>
