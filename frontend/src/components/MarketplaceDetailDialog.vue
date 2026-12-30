<script setup lang="ts">
import { ref, watch } from 'vue'
import type { MarketplacePlugin } from '../types'
import UiModal from './UiModal.vue'
import UiBadge from './UiBadge.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps<{
  plugin: MarketplacePlugin | null
  categoryLabel: string
  installing: boolean
}>()

const emit = defineEmits<{
  close: []
  install: [payload: { plugin: MarketplacePlugin; enable: boolean; useMirror: boolean }]
  openGit: [pluginId: string]
}>()

const enableAfter = ref(false)
const useMirror = ref(false)

watch(
  () => props.plugin,
  (item) => {
    enableAfter.value = false
    useMirror.value = Boolean(item?.mirror_repo)
  },
)

function pageModeLabel(mode: MarketplacePlugin['page_mode']) {
  return mode === 'source' ? '源码构建' : mode === 'prebuilt' ? '预构建' : '无'
}

function submitInstall() {
  if (!props.plugin || props.installing || !props.plugin.compatible) return
  emit('install', {
    plugin: props.plugin,
    enable: enableAfter.value,
    useMirror: Boolean(props.plugin.mirror_repo) && useMirror.value,
  })
}
</script>

<template>
  <UiModal
    :open="!!plugin"
    :title="plugin ? plugin.name : '插件详情'"
    @close="!installing && emit('close')"
  >
    <template v-if="plugin">
      <div class="mkt-detail-head">
        <span class="plugin-icon"><UiIcon :name="plugin.icon || 'plugins'" :size="24" /></span>
        <div class="mkt-detail-title">
          <div class="mkt-detail-badges">
            <UiBadge v-if="plugin.verified" status="done" label="官方认证" :dot="false" />
            <UiBadge v-if="plugin.installed_marketplace_bound" status="neutral" label="市场托管" :dot="false" />
            <UiBadge v-if="plugin.update_available" status="warning" label="可更新" />
            <UiBadge v-else-if="plugin.installed" status="enabled" label="已安装" />
            <UiBadge v-if="!plugin.compatible" status="error" label="版本不兼容" />
          </div>
          <span class="mono mkt-detail-id">{{ plugin.id }}</span>
        </div>
      </div>

      <p v-if="plugin.summary" class="mkt-detail-summary">{{ plugin.summary }}</p>

      <div class="mkt-detail-list">
        <div class="mkt-detail-row">
          <span>分类</span>
          <span>{{ categoryLabel }}</span>
        </div>
        <div v-if="plugin.version || plugin.installed_version" class="mkt-detail-row">
          <span>版本</span>
          <span class="mono">
            {{ plugin.version || '—' }}
            <template v-if="plugin.installed_version">（已装 {{ plugin.installed_version }}）</template>
          </span>
        </div>
        <div v-if="plugin.requires_sakubot" class="mkt-detail-row">
          <span>兼容要求</span>
          <code class="mono">SakuBot {{ plugin.requires_sakubot }}</code>
        </div>
        <div v-if="plugin.author.name" class="mkt-detail-row">
          <span>作者</span>
          <a
            v-if="plugin.author.url"
            class="mkt-link"
            :href="plugin.author.url"
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ plugin.author.name }}
          </a>
          <span v-else>{{ plugin.author.name }}</span>
        </div>
        <div v-if="plugin.license" class="mkt-detail-row">
          <span>协议</span>
          <span class="mono">{{ plugin.license }}</span>
        </div>
        <div class="mkt-detail-row">
          <span>市场源</span>
          <span>{{ plugin.source_name }}</span>
        </div>
        <div v-if="plugin.installed_marketplace_bound" class="mkt-detail-row">
          <span>更新绑定</span>
          <span>{{ plugin.installed_marketplace_source_name || plugin.installed_marketplace_source_id }}</span>
        </div>
        <div class="mkt-detail-row">
          <span>仓库</span>
          <code class="mono mkt-code">{{ plugin.repo }}</code>
        </div>
        <div v-if="plugin.subdir" class="mkt-detail-row">
          <span>子目录</span>
          <code class="mono">{{ plugin.subdir }}</code>
        </div>
        <div class="mkt-detail-row">
          <span>页面</span>
          <span>{{ pageModeLabel(plugin.page_mode) }}</span>
        </div>
        <div v-if="plugin.commit || plugin.latest_commit" class="mkt-detail-row">
          <span>注册提交</span>
          <code class="mono">{{ (plugin.commit || plugin.latest_commit).slice(0, 12) }}</code>
        </div>
        <div v-if="plugin.updated_at" class="mkt-detail-row">
          <span>更新时间</span>
          <span class="mono">{{ plugin.updated_at }}</span>
        </div>
        <div v-if="plugin.dependencies.length" class="mkt-detail-row mkt-detail-row-top">
          <span>Python 依赖</span>
          <div class="mkt-chips">
            <code v-for="dep in plugin.dependencies" :key="dep" class="mkt-chip mono">{{ dep }}</code>
          </div>
        </div>
        <div v-if="plugin.tags.length" class="mkt-detail-row mkt-detail-row-top">
          <span>标签</span>
          <div class="mkt-chips">
            <span v-for="tag in plugin.tags" :key="tag" class="mkt-chip">{{ tag }}</span>
          </div>
        </div>
      </div>

      <div v-if="!plugin.installed" class="mkt-install-options">
        <label class="check-label">
          <SCheckbox v-model="enableAfter" :disabled="installing || !plugin.compatible" />
          安装后启用
        </label>
        <label v-if="plugin.mirror_repo" class="check-label">
          <SCheckbox v-model="useMirror" :disabled="installing || !plugin.compatible" />
          使用 Git 镜像
        </label>
        <p v-if="!plugin.compatible" class="mkt-error" role="alert">{{ plugin.compatibility_reason }}</p>
        <p v-else class="mkt-warning">第三方插件将在 SakuBot 进程中执行代码。</p>
      </div>
    </template>

    <template #footer-left>
      <a
        v-if="plugin?.homepage"
        class="button"
        :href="plugin.homepage"
        target="_blank"
        rel="noopener noreferrer"
      >
        <UiIcon name="external" :size="15" />
        仓库主页
      </a>
    </template>
    <template #footer>
      <SButton :disabled="installing" @click="emit('close')">关闭</SButton>
      <SButton
        v-if="plugin && !plugin.installed"
        variant="primary"
        icon="download"
        :loading="installing"
        :disabled="!plugin.compatible"
        @click="submitInstall"
      >
        安装
      </SButton>
      <SButton
        v-else-if="plugin?.installed && plugin.installed_has_git"
        variant="primary"
        icon="gitUpdate"
        @click="emit('openGit', plugin.id)"
      >
        检查更新
      </SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.mkt-detail-head {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 14px;
}
.mkt-detail-title {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.mkt-detail-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.mkt-detail-id {
  font-size: 11px;
  color: var(--muted);
}
.mkt-detail-summary {
  margin: 0 0 16px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink);
}
.mkt-detail-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
}
.mkt-detail-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  min-width: 0;
}
.mkt-detail-row-top {
  align-items: flex-start;
}
.mkt-detail-row > span:first-child {
  color: var(--muted);
  flex-shrink: 0;
}
.mkt-code {
  overflow-wrap: anywhere;
  text-align: right;
  font-size: 11px;
}
.mkt-link {
  color: var(--accent);
  text-decoration: none;
}
.mkt-link:hover {
  text-decoration: underline;
}
.mkt-chips {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}
.mkt-chip {
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  font-size: 11px;
}
.mkt-install-options {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mkt-warning {
  margin: 0;
  font-size: 12px;
  color: var(--warning);
}
.mkt-error {
  margin: 0;
  font-size: 12px;
  color: var(--negative);
}
</style>
