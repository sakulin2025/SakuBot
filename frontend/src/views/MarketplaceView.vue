<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'
import { waitOperation } from '../systemOperations'
import { useConsole } from '../stores/console'
import type { MarketplacePlugin, MarketplaceSnapshot, PluginInfo } from '../types'
import UiIcon from '../components/UiIcon.vue'
import UiBadge from '../components/UiBadge.vue'
import UiEmpty from '../components/UiEmpty.vue'
import GitSourceDialog from '../components/GitSourceDialog.vue'
import MarketplaceDetailDialog from '../components/MarketplaceDetailDialog.vue'
import MarketplaceSourcesDialog from '../components/MarketplaceSourcesDialog.vue'
import MarketplaceSubmitDialog from '../components/MarketplaceSubmitDialog.vue'

const store = useConsole()
const controller = new AbortController()
const { signal } = controller

const snapshot = ref<MarketplaceSnapshot | null>(null)
const loading = ref(true)
const refreshing = ref(false)
const savingSettings = ref(false)
const installing = ref(false)
const loadError = ref('')

const query = ref('')
const categoryFilter = ref('')
const statusFilter = ref<'all' | 'not_installed' | 'installed' | 'updatable' | 'compatible'>('all')
const sourceFilter = ref('')
const tagFilter = ref('')

const detailPlugin = ref<MarketplacePlugin | null>(null)
const sourcesOpen = ref(false)
const submitOpen = ref(false)
const gitSourcePlugin = ref<PluginInfo | null>(null)

const categoryMap = computed(() => {
  const map: Record<string, string> = {}
  for (const cat of snapshot.value?.categories || []) map[cat.id] = cat.label
  return map
})

const enabledSources = computed(() => (snapshot.value?.sources || []).filter((item) => item.enabled))
const troubledSources = computed(() =>
  enabledSources.value.filter((item) => item.status === 'error' || item.status === 'stale'),
)

const filtered = computed(() => {
  const items = snapshot.value?.items || []
  const keyword = query.value.trim().toLowerCase()
  return items.filter((item) => {
    if (categoryFilter.value && item.category !== categoryFilter.value) return false
    if (sourceFilter.value && item.source_id !== sourceFilter.value) return false
    if (tagFilter.value && !item.tags.includes(tagFilter.value)) return false
    if (statusFilter.value === 'not_installed' && item.installed) return false
    if (statusFilter.value === 'installed' && !item.installed) return false
    if (statusFilter.value === 'updatable' && !item.update_available) return false
    if (statusFilter.value === 'compatible' && !item.compatible) return false
    if (!keyword) return true
    const haystack = [
      item.id,
      item.name,
      item.summary,
      item.author.name,
      item.author.github,
      ...item.tags,
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(keyword)
  })
})

function syncSelectedDetail() {
  if (!detailPlugin.value || !snapshot.value) return
  const updated = snapshot.value.items.find(
    (item) => item.id === detailPlugin.value!.id && item.source_id === detailPlugin.value!.source_id,
  )
  if (updated) detailPlugin.value = updated
}

async function load(force = false, sourceId = '') {
  if (force) refreshing.value = true
  else if (!snapshot.value) loading.value = true
  loadError.value = ''
  try {
    snapshot.value = force
      ? await api<MarketplaceSnapshot>('plugin-marketplace/refresh', {
          method: 'POST',
          body: sourceId ? { source_id: sourceId } : {},
          timeout: 30000,
          signal,
        })
      : await api<MarketplaceSnapshot>('plugin-marketplace', { timeout: 30000, signal })
    syncSelectedDetail()
  } catch (error) {
    if (signal.aborted) return
    const message = error instanceof Error ? error.message : '加载插件市场失败'
    loadError.value = message
    if (force) store.toast(message, true)
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

async function saveSettings(payload: Record<string, unknown>) {
  if (savingSettings.value) return
  savingSettings.value = true
  try {
    snapshot.value = await api<MarketplaceSnapshot>('plugin-marketplace/settings', {
      method: 'PUT',
      body: payload,
      timeout: 30000,
      signal,
    })
    sourcesOpen.value = false
    syncSelectedDetail()
    store.toast('市场配置已保存')
  } catch (error) {
    if (signal.aborted) return
    store.toast(error instanceof Error ? error.message : '保存市场配置失败', true)
  } finally {
    savingSettings.value = false
  }
}

async function installPlugin(payload: { plugin: MarketplacePlugin; enable: boolean; useMirror: boolean }) {
  if (installing.value) return
  installing.value = true
  try {
    const receipt = await api<{ operation_id: string }>('plugin-marketplace/install', {
      method: 'POST',
      body: {
        source_id: payload.plugin.source_id,
        plugin_id: payload.plugin.id,
        enable: payload.enable,
        use_mirror: payload.useMirror,
      },
      timeout: 30000,
      signal,
    })
    const operation = await waitOperation(receipt.operation_id, signal)
    if (signal.aborted) return
    await store.refresh()
    await load(false)
    detailPlugin.value = null
    store.toast(operation.result?.name ? '已安装 ' + operation.result.name : '已安装 ' + payload.plugin.name)
  } catch (error) {
    if (signal.aborted) return
    store.toast(error instanceof Error ? error.message : '安装失败', true)
  } finally {
    installing.value = false
  }
}

function openGitUpdate(pluginId: string) {
  const local = store.plugins.find((item) => item.name === pluginId)
  if (!local?.source) {
    store.toast('该插件未绑定 Git 来源', true)
    return
  }
  detailPlugin.value = null
  gitSourcePlugin.value = local
}

function cardStatus(item: MarketplacePlugin): { status: string; label: string } {
  if (!item.compatible) return { status: 'error', label: '不兼容' }
  if (item.update_available) return { status: 'warning', label: '可更新' }
  if (item.installed) {
    if (item.installed_state === 'enabled') return { status: 'enabled', label: '已启用' }
    if (item.installed_state === 'pending_configuration') return { status: 'pending_configuration', label: '待配置' }
    if (item.installed_state === 'unavailable') return { status: 'unavailable', label: '不可用' }
    return { status: 'disabled', label: '已安装' }
  }
  return { status: 'neutral', label: categoryMap.value[item.category] || item.category }
}

function toggleTag(tag: string) {
  tagFilter.value = tagFilter.value === tag ? '' : tag
}

onMounted(() => load(false))
onUnmounted(() => controller.abort())
watch(
  () => store.status?.registry_revision,
  () => {
    if (snapshot.value) void load(false)
  },
)
</script>

<template>
  <div class="page-toolbar mkt-toolbar">
    <div class="search-field">
      <UiIcon name="search" :size="17" />
      <SInput v-model="query" placeholder="搜索插件、作者或标签" aria-label="搜索市场插件" />
    </div>
    <div class="mkt-filters">
      <SSelect v-model="categoryFilter" aria-label="按分类筛选">
        <option value="">全部分类</option>
        <option v-for="cat in snapshot?.categories || []" :key="cat.id" :value="cat.id">{{ cat.label }}</option>
      </SSelect>
      <SSelect v-model="statusFilter" aria-label="按状态筛选">
        <option value="all">全部状态</option>
        <option value="not_installed">未安装</option>
        <option value="installed">已安装</option>
        <option value="updatable">可更新</option>
        <option value="compatible">仅兼容</option>
      </SSelect>
      <SSelect v-if="enabledSources.length > 1" v-model="sourceFilter" aria-label="按市场源筛选">
        <option value="">全部市场源</option>
        <option v-for="src in enabledSources" :key="src.id" :value="src.id">{{ src.name }}</option>
      </SSelect>
      <SButton v-if="tagFilter" size="small" icon="close" @click="tagFilter = ''">标签：{{ tagFilter }}</SButton>
    </div>
  </div>

  <div v-if="troubledSources.length" class="mkt-alerts" role="status">
    <div v-for="src in troubledSources" :key="src.id" class="mkt-alert-row">
      <UiBadge
        :status="src.status === 'stale' ? 'warning' : 'error'"
        :label="src.status === 'stale' ? '缓存' : '异常'"
      />
      <strong>{{ src.name }}</strong>
      <span class="mkt-alert-error">{{ src.error }}</span>
      <SButton
        size="small"
        icon="refresh"
        :disabled="refreshing"
        @click="load(true, src.id)"
      >
        重试
      </SButton>
    </div>
  </div>

  <Teleport to="body">
    <div class="floating-actions">
      <SButton icon="settings" :disabled="installing" @click="sourcesOpen = true">市场源</SButton>
      <SButton icon="pr" :disabled="installing" @click="submitOpen = true">提交插件</SButton>
      <SButton icon="refresh" :loading="refreshing" :disabled="loading || installing" @click="load(true)">
        刷新
      </SButton>
    </div>
  </Teleport>

  <div class="plugin-section">
    <div v-if="loading && !snapshot" class="mkt-loading">
      <SSpinner />
    </div>
    <div v-else-if="loadError && !snapshot" class="mkt-error-box" role="alert">
      <span>{{ loadError }}</span>
      <SButton size="small" icon="refresh" @click="load(true)">重试</SButton>
    </div>
    <div v-else-if="filtered.length" class="plugin-grid">
      <section v-for="item in filtered" :key="item.source_id + ':' + item.id" class="plugin-card mkt-card">
        <div class="plugin-card-top mkt-card-top">
          <span class="plugin-icon"><UiIcon :name="item.icon || 'plugins'" :size="26" /></span>
          <div class="mkt-card-badges">
            <UiBadge v-if="item.verified" status="done" label="官方" :dot="false" />
            <UiBadge v-if="item.version" status="neutral" :label="'v' + item.version" :dot="false" />
          </div>
        </div>

        <div class="plugin-name-row">
          <h2>{{ item.name }}</h2>
          <UiBadge v-if="item.installed_preinstalled" status="neutral" label="预装" :dot="false" class="plugin-core-tag" />
        </div>

        <div class="mkt-meta-row">
          <span class="plugin-id mono">{{ item.id }}</span>
          <span v-if="item.author.name" class="mkt-meta-sep">·</span>
          <span v-if="item.author.name" class="mkt-meta-author">{{ item.author.name }}</span>
          <span v-if="item.stars > 0" class="mkt-stars">
            <UiIcon name="star" :size="12" />
            {{ item.stars }}
          </span>
        </div>

        <p class="mkt-summary">{{ item.summary || '—' }}</p>

        <div v-if="item.tags.length" class="mkt-tags">
          <button
            v-for="tag in item.tags.slice(0, 3)"
            :key="tag"
            type="button"
            class="mkt-tag"
            :class="{ active: tagFilter === tag }"
            @click="toggleTag(tag)"
          >
            {{ tag }}
          </button>
        </div>

        <div class="plugin-card-bottom">
          <UiBadge
            :status="cardStatus(item).status"
            :label="cardStatus(item).label"
            :dot="cardStatus(item).status !== 'neutral'"
          />
          <div class="plugin-actions">
            <SButton
              class="plugin-action"
              icon="eye"
              title="查看详情"
              aria-label="查看详情"
              @click="detailPlugin = item"
            />
            <a
              v-if="item.homepage"
              class="plugin-action"
              :href="item.homepage"
              target="_blank"
              rel="noopener noreferrer"
              title="打开仓库"
              aria-label="打开仓库"
            >
              <UiIcon name="external" :size="16" />
            </a>
            <SButton
              v-if="item.installed && item.installed_has_git"
              class="plugin-action"
              :icon="item.update_available ? 'gitUpdate' : 'git'"
              :disabled="installing"
              :title="item.update_available ? '检查更新' : 'Git 来源'"
              :aria-label="item.update_available ? '检查更新' : 'Git 来源'"
              @click="openGitUpdate(item.id)"
            />
            <SButton
              v-else-if="!item.installed"
              class="plugin-action"
              icon="download"
              :disabled="installing || !item.compatible"
              :title="item.compatible ? '安装插件' : item.compatibility_reason"
              :aria-label="item.compatible ? '安装插件' : item.compatibility_reason"
              @click="detailPlugin = item"
            />
          </div>
        </div>
      </section>
    </div>
    <UiEmpty v-else label="暂无匹配的插件" icon="store" />
  </div>

  <MarketplaceDetailDialog
    :plugin="detailPlugin"
    :category-label="detailPlugin ? (categoryMap[detailPlugin.category] || detailPlugin.category) : ''"
    :installing="installing"
    @close="detailPlugin = null"
    @install="installPlugin"
    @open-git="openGitUpdate"
  />

  <MarketplaceSourcesDialog
    :open="sourcesOpen"
    :sources="snapshot?.sources || []"
    :settings="snapshot?.settings || { raw_mirror: '', git_mirror: '', github_token_configured: false }"
    :default-repository="snapshot?.default_repository || 'sakulin2025/sakubot-marketplace'"
    :saving="savingSettings"
    @close="sourcesOpen = false"
    @save="saveSettings"
  />

  <MarketplaceSubmitDialog
    :open="submitOpen"
    :sources="snapshot?.sources || []"
    :categories="snapshot?.categories || []"
    :default-repository="snapshot?.default_repository || 'sakulin2025/sakubot-marketplace'"
    @close="submitOpen = false"
  />

  <GitSourceDialog
    v-if="gitSourcePlugin?.source"
    :name="gitSourcePlugin.name"
    :initial="gitSourcePlugin.source"
    @close="gitSourcePlugin = null; load(false)"
  />
</template>

<style scoped>
.plugin-section {
  margin-top: 22px;
}
.mkt-toolbar {
  flex-wrap: wrap;
}
.mkt-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.mkt-alerts {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 16px;
}
.mkt-alert-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
  font-size: 12px;
}
.mkt-alert-error {
  color: var(--muted);
  flex: 1;
  min-width: 160px;
}
.mkt-loading,
.mkt-error-box {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 48px 16px;
  color: var(--muted);
  font-size: 13px;
}
.mkt-card {
  display: flex;
  flex-direction: column;
}
.mkt-card-top {
  margin-bottom: 18px;
}
.mkt-card-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.mkt-meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  font-size: 11px;
  color: var(--muted);
  min-width: 0;
}
.mkt-meta-row .plugin-id {
  margin-top: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mkt-meta-sep {
  opacity: 0.5;
}
.mkt-meta-author {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mkt-stars {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}
.mkt-summary {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--muted);
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  min-height: 38px;
}
.mkt-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 12px 0 16px;
}
.mkt-tag {
  padding: 2px 8px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--muted);
  font-size: 10px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s, background 0.15s;
}
.mkt-tag:hover,
.mkt-tag.active {
  color: var(--accent);
  border-color: var(--accent-border);
  background: var(--accent-soft);
}
.mkt-card .plugin-card-bottom {
  margin-top: auto;
  padding-top: 16px;
}
</style>
