<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { api, formatDate } from '../api'
import { useConsole } from '../stores/console'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
defineProps<{ embedded?: boolean }>()
const store = useConsole()
interface AffectItem { dimension: string; title: string; kind: 'stored' | 'computed' | 'text'; minimum: number | null; maximum: number | null; description: string; declared_by: string; value: number | null; text: string | null; updated: number | null; by: string; note: string }
interface HistoryItem { dimension: string; value: number; at: number; by: string; note: string }
const items = ref<AffectItem[]>([])
const busy = ref(false)
const editing = ref<AffectItem | null>(null)
const form = reactive({ value: '', note: '', text: '' })
const historyFor = ref('')
const historyItems = ref<HistoryItem[]>([])
const clearing = ref<AffectItem | null>(null)
const kindLabel = (kind: string) => kind === 'computed' ? '计算' : kind === 'text' ? '文本' : '数值'
const sourceLabel = (by: string) => by === 'main' ? '主智能体' : by === 'console' ? '控制台' : by || '—'
const hasValue = (row: AffectItem) => row.value !== null || !!row.text
async function load() {
  try {
    items.value = (await api<{ items: AffectItem[] }>('agent-affect')).items
  } catch {
    store.toast('加载失败', true)
  }
}
function edit(row: AffectItem) {
  editing.value = row
  form.value = row.value === null ? '' : String(row.value)
  form.note = row.note
  form.text = row.text || ''
}
async function save() {
  if (!editing.value) return
  busy.value = true
  try {
    if (editing.value.kind === 'text') {
      await api('agent-affect', { method: 'PATCH', body: { dimension: editing.value.dimension, text: form.text } })
    } else {
      const value = Number(form.value)
      if (form.value.trim() === '' || !Number.isFinite(value)) { store.toast('请输入有效数值', true); return }
      await api('agent-affect', { method: 'PATCH', body: { dimension: editing.value.dimension, value, note: form.note } })
    }
    editing.value = null
    store.toast('已保存')
    await load()
  } catch (error) {
    store.toast(error instanceof Error ? error.message : '保存失败', true)
  } finally {
    busy.value = false
  }
}
async function openHistory(row: AffectItem) {
  historyFor.value = row.dimension
  historyItems.value = []
  try {
    historyItems.value = (await api<{ items: HistoryItem[] }>('agent-affect?history=100&dimension=' + encodeURIComponent(row.dimension))).items
  } catch {
    store.toast('加载失败', true)
  }
}
async function clear() {
  if (!clearing.value) return
  busy.value = true
  try {
    await api('agent-affect/' + encodeURIComponent(clearing.value.dimension), { method: 'DELETE' })
    clearing.value = null
    store.toast('已清除')
    await load()
  } catch (error) {
    store.toast(error instanceof Error ? error.message : '清除失败', true)
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>
<template>
  <Teleport to="body"><div class="floating-actions">
    <SButton class="button" @click="load">刷新</SButton>
  </div></Teleport>
  <SCard class="surface table-surface">
    <div class="table-scroll">
      <STable class="data-table">
        <thead>
          <tr>
            <th>维度</th>
            <th>类型</th>
            <th>当前值</th>
            <th>范围</th>
            <th>来源</th>
            <th>更新时间</th>
            <th>备注</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in items" :key="row.dimension">
            <td>{{ row.title }}<small class="cell-sub">{{ row.dimension }}</small></td>
            <td>{{ kindLabel(row.kind) }}</td>
            <td>{{ row.kind === 'text' ? (row.text || '—') : (row.value === null ? '—' : row.value) }}</td>
            <td>{{ row.kind === 'text' ? '—' : row.minimum === null ? '未声明' : row.minimum + ' ~ ' + row.maximum }}</td>
            <td>{{ sourceLabel(row.by) }}</td>
            <td>{{ row.updated ? formatDate(row.updated) : '—' }}</td>
            <td>{{ row.note || '—' }}</td>
            <td class="row-actions">
              <SButton :disabled="busy || row.kind === 'computed'" @click="edit(row)">修改</SButton>
              <SButton :disabled="busy || row.kind !== 'stored' || row.value === null" @click="openHistory(row)">历史</SButton>
              <SButton :disabled="busy || row.kind === 'computed' || !hasValue(row)" variant="danger" @click="clearing = row">清除</SButton>
            </td>
          </tr>
        </tbody>
      </STable>
    </div>
    <UiEmpty v-if="!items.length" />
  </SCard>
  <UiModal :open="!!editing" :title="'修改 ' + (editing?.title || '')" @close="editing = null">
    <SForm>
      <template v-if="editing?.kind === 'text'">
        <SFormItem label="内容（最多500字符）">
          <STextarea v-model="form.text" autosize aria-label="内容" />
        </SFormItem>
      </template>
      <template v-else>
        <SFormItem :label="'数值' + (editing && editing.minimum !== null ? '（' + editing.minimum + ' ~ ' + editing.maximum + '）' : '')">
          <SInput v-model="form.value" type="number" aria-label="数值" />
        </SFormItem>
        <SFormItem label="备注">
          <STextarea v-model="form.note" autosize aria-label="备注" />
        </SFormItem>
      </template>
    </SForm>
    <template #footer>
      <SButton @click="editing = null">取消</SButton>
      <SButton variant="primary" :disabled="busy" @click="save">保存</SButton>
    </template>
  </UiModal>
  <UiModal :open="!!historyFor" :title="'变化历史 · ' + historyFor" wide @close="historyFor = ''">
    <div class="table-scroll">
      <STable>
        <thead><tr><th>时间</th><th>数值</th><th>来源</th><th>备注</th></tr></thead>
        <tbody>
          <tr v-for="(row, index) in historyItems" :key="index">
            <td>{{ formatDate(row.at) }}</td>
            <td>{{ row.value }}</td>
            <td>{{ sourceLabel(row.by) }}</td>
            <td>{{ row.note || '—' }}</td>
          </tr>
        </tbody>
      </STable>
    </div>
    <UiEmpty v-if="!historyItems.length" />
  </UiModal>
  <UiModal :open="!!clearing" title="清除状态值" @close="clearing = null">
    清除「{{ clearing?.title }}」的当前值与全部历史；维度声明保留，插件或主智能体可重新报告。
    <template #footer>
      <SButton @click="clearing = null">取消</SButton>
      <SButton variant="danger" :disabled="busy" @click="clear">清除</SButton>
    </template>
  </UiModal>
</template>