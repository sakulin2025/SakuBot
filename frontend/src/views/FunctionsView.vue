<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { api } from '../api'
import { useConsole } from '../stores/console'
import UiIcon from '../components/UiIcon.vue'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
import type { FunctionInfo } from '../types'
defineProps<{ embedded?: boolean }>()
const store = useConsole()
const items = ref<FunctionInfo[]>([])
const query = ref('')
const sourceFilter = ref('')
const exposureFilter = ref('')
const audienceFilter = ref('')
const agentId = ref('main')
const toolLoading = ref<'deferred' | 'eager'>('deferred')
const agents = computed(() => store.agents.filter((agent) => !agent.ephemeral))
const page = ref(1)
const pageSize = 20
const exposureLabels = { core: '常驻', deferred: '按需', internal: '不注入' }
const audienceLabels = { main: '主智能体', all: '通用' }
const loading = ref(false)
const detail = ref<FunctionInfo | null>(null)
const sources = computed(() =>
  [...new Map(items.value.map((fn) => [fn.plugin_id, fn.source_label || fn.plugin_id])).entries()]
    .map(([value, label]) => ({ value, label: label === value ? label : `${label} · ${value}` }))
    .sort((a, b) => a.label.localeCompare(b.label, 'zh-CN')),
)
const filtered = computed(() => {
  const search = query.value.trim().toLowerCase()
  return items.value.filter((fn) =>
    (!sourceFilter.value || fn.plugin_id === sourceFilter.value) &&
    (!exposureFilter.value || fn.exposure === exposureFilter.value) &&
    (!audienceFilter.value || fn.audience === audienceFilter.value) &&
    ((fn.source_label || fn.plugin_id) + '.' + fn.name + ' ' + fn.plugin_id + ' ' + fn.description).toLowerCase().includes(search),
  )
})
const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / pageSize)))
const paged = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([query, sourceFilter, exposureFilter, audienceFilter], () => { page.value = 1 })
watch(pages, (value) => { page.value = Math.min(page.value, value) })
watch(sources, (value) => {
  if (sourceFilter.value && !value.some((source) => source.value === sourceFilter.value)) sourceFilter.value = ''
})
let controller: AbortController | undefined
let request = 0
async function load() {
  controller?.abort()
  const current = controller = new AbortController()
  const epoch = ++request
  loading.value = true
  try {
    const data = await api<{ items: FunctionInfo[]; tool_loading: 'deferred' | 'eager' }>(
      'functions?' + new URLSearchParams({ agent_id: agentId.value }), { signal: current.signal },
    )
    if (epoch !== request) return
    items.value = data.items
    toolLoading.value = data.tool_loading
  } catch {
    if (!current.signal.aborted) store.toast('加载失败', true)
  } finally {
    if (epoch === request) loading.value = false
  }
}
onMounted(() => {
  void store.refreshAgents().catch(() => store.toast('智能体列表加载失败', true))
  void load()
})
onBeforeUnmount(() => { ++request; controller?.abort() })
watch(agentId, () => {
  items.value = []
  toolLoading.value = 'deferred'
  sourceFilter.value = ''
  detail.value = null
  page.value = 1
  void load()
})
watch(agents, (value) => {
  if (agentId.value !== 'main' && !value.some((agent) => agent.id === agentId.value)) agentId.value = 'main'
})
watch([() => store.status?.registry_revision, () => store.status?.agents_revision], load)
</script>
<template>
  <SPageHeader v-if="!embedded" title="可用函数" floating>
    <SButton :loading="loading" @click="load">刷新</SButton>
  </SPageHeader>
  <div class="page-toolbar functions-toolbar">
    <SSelect v-model="agentId" aria-label="查看智能体" filterable>
      <option v-for="agent in agents" :key="agent.id" :value="agent.id">{{ agent.name }}</option>
    </SSelect>
    <div class="search-field">
      <UiIcon name="search" :size="17" />
      <SInput v-model="query" placeholder="搜索函数" aria-label="搜索函数" />
    </div>
    <SSelect v-model="sourceFilter" class="function-source-filter" aria-label="来源" filterable>
      <option value="">全部来源</option>
      <option v-for="source in sources" :key="source.value" :value="source.value">{{ source.label }}</option>
    </SSelect>
    <SSelect v-model="audienceFilter" aria-label="调用范围">
      <option value="">全部调用范围</option>
      <option v-for="(label, value) in audienceLabels" :key="value" :value="value">{{ label }}</option>
    </SSelect>
    <SSelect v-model="exposureFilter" aria-label="展示模式">
      <option value="">全部展示模式</option>
      <option v-for="(label, value) in exposureLabels" :key="value" :value="value">{{ label }}</option>
    </SSelect>
    <span class="subtle">{{ toolLoading === 'eager' ? '通用工具定义自动提供' : '按需工具定义手动加载' }}</span>
    <SButton v-if="embedded" :loading="loading" @click="load">刷新</SButton>
  </div>
  <SCard class="table-surface">
    <div class="table-scroll">
      <STable class="functions-table">
        <colgroup>
          <col class="function-name-column" />
          <col style="width: 80px" />
          <col style="width: 96px" />
          <col />
          <col class="function-action-column" />
        </colgroup>
        <thead>
          <tr>
            <th>函数</th>
            <th>展示</th>
            <th>调用范围</th>
            <th>描述</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="fn in paged" :key="fn.plugin_id + '.' + fn.name">
            <td>
              <div class="function-name mono" :title="fn.plugin_id + '.' + fn.name">
                <span class="function-source">{{ fn.source_label || fn.plugin_id }}.</span>
                <strong>{{ fn.name }}</strong>
              </div>
            </td>
            <td>{{ exposureLabels[fn.exposure] || '按需' }}</td>
            <td>{{ audienceLabels[fn.audience] || '通用' }}</td>
            <td>
              <div class="function-description">{{ fn.description || '—' }}</div>
            </td>
            <td><SButton variant="text" @click="detail = fn">详情</SButton></td>
          </tr>
        </tbody>
      </STable>
    </div>
    <UiEmpty v-if="!filtered.length" :label="loading ? '加载中' : query || sourceFilter || exposureFilter || audienceFilter ? '暂无匹配函数' : '暂无函数'" />
    <nav v-if="filtered.length" class="pagination function-pagination" aria-label="函数列表分页">
      <span aria-live="polite">共 {{ filtered.length }} 条 · 每页 {{ pageSize }} 条</span>
      <div>
        <SButton size="small" :disabled="page === 1" @click="page = 1">首页</SButton>
        <SButton class="icon-button" aria-label="上一页" :disabled="page === 1" @click="page--">
          <UiIcon name="left" :size="17" />
        </SButton>
        <span aria-live="polite">{{ page }} / {{ pages }}</span>
        <SButton class="icon-button" aria-label="下一页" :disabled="page === pages" @click="page++">
          <UiIcon name="right" :size="17" />
        </SButton>
        <SButton size="small" :disabled="page === pages" @click="page = pages">末页</SButton>
      </div>
    </nav>
  </SCard>
  <UiModal
    :open="!!detail"
    :title="detail ? detail.plugin_id + '.' + detail.name : '函数'"
    wide
    @close="detail = null"
  >
    <dl class="detail-grid">
      <dt>描述</dt>
      <dd>{{ detail?.description }}</dd>
      <dt>展示</dt>
      <dd>{{ detail ? exposureLabels[detail.exposure] : '' }}；仅影响定义注入，已知名称和参数可按当前权限调用。</dd>
      <dt>调用范围</dt>
      <dd>{{ detail ? audienceLabels[detail.audience] : '' }}</dd>
    </dl>
    <h3>参数</h3>
    <pre class="json-block">{{ JSON.stringify(detail?.parameters, null, 2) }}</pre>
  </UiModal>
</template>
<style scoped>
.functions-toolbar {
  flex-wrap: wrap;
  justify-content: flex-start;
}
.function-source-filter {
  width: 220px;
}
.function-pagination {
  flex-wrap: wrap;
  gap: 12px;
}
.function-pagination > div {
  align-items: center;
  margin-left: auto;
}
.functions-table {
  table-layout: fixed;
  min-width: 736px;
}
.function-name-column {
  width: 34%;
}
.function-action-column {
  width: 76px;
}
.function-name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.function-source {
  color: var(--muted);
  font-weight: 400;
}
.function-description {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 1.65;
  color: var(--ink);
}
</style>
