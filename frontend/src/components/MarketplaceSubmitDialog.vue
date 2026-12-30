<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useConsole } from '../stores/console'
import type { MarketplaceCategory, MarketplaceSource } from '../types'
import UiModal from './UiModal.vue'

const props = defineProps<{
  open: boolean
  sources: MarketplaceSource[]
  categories: MarketplaceCategory[]
  defaultRepository: string
}>()

const emit = defineEmits<{ close: [] }>()
const store = useConsole()

const targetSourceId = ref('')
const draft = reactive({
  id: '',
  name: '',
  summary: '',
  repo: '',
  ref: 'main',
  subdir: '',
  authorName: '',
  authorGithub: '',
  category: 'utility',
  tags: '',
  icon: 'plugins',
  license: 'MPL-2.0',
})

const submittableSources = computed(() =>
  props.sources.filter((item) => item.enabled && (item.submit_pr_url || item.registry_repository)),
)

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return
    targetSourceId.value = submittableSources.value[0]?.id || ''
  },
)

const selectedSource = computed(() =>
  submittableSources.value.find((item) => item.id === targetSourceId.value) || submittableSources.value[0] || null,
)

const parsedTags = computed(() =>
  draft.tags
    .split(/[,，\s]+/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
    .slice(0, 8),
)

const submissionPayload = computed(() => {
  const repo = draft.repo.trim()
  const homepage = repo.startsWith('https://') ? repo.replace(/\.git$/i, '') : ''
  const github = draft.authorGithub.trim()
  return {
    id: draft.id.trim(),
    name: draft.name.trim(),
    summary: draft.summary.trim(),
    author: {
      name: draft.authorName.trim() || github,
      github,
      url: github ? `https://github.com/${github}` : '',
    },
    repo,
    ref: draft.ref.trim(),
    subdir: draft.subdir.trim(),
    homepage,
    category: draft.category,
    tags: parsedTags.value,
    icon: draft.icon.trim() || 'plugins',
    license: draft.license.trim(),
  }
})

const previewJson = computed(() => JSON.stringify(submissionPayload.value, null, 2) + '\n')

const validationError = computed(() => {
  const p = submissionPayload.value
  if (!p.id) return '请输入插件 ID'
  if (!/^[a-z][a-z0-9_]{0,40}$/.test(p.id)) return '插件 ID 须匹配 ^[a-z][a-z0-9_]{0,40}$'
  if (!p.name) return '请输入插件名称'
  if (!p.summary) return '请输入插件简介'
  if (!p.author.name) return '请输入作者名称或 GitHub 用户名'
  if (!/^https:\/\/[^\s?#]+$/i.test(p.repo)) return '仓库地址须为公开 https:// 链接'
  return ''
})

const prHref = computed(() => {
  const p = submissionPayload.value
  const src = selectedSource.value
  const repoSlug = src?.registry_repository || props.defaultRepository
  const branch = src?.registry_branch || 'main'
  if (src?.submit_pr_url && !src.registry_repository) {
    return src.submit_pr_url
  }
  const filename = (p.id || 'my_plugin') + '.json'
  const query = new URLSearchParams({ filename, value: previewJson.value })
  return `https://github.com/${repoSlug}/new/${encodeURIComponent(branch)}/plugins?${query.toString()}`
})

async function copyJson() {
  try {
    await navigator.clipboard.writeText(previewJson.value)
    store.toast('已复制 JSON')
  } catch {
    store.toast('复制失败', true)
  }
}

function openGitHubPr() {
  if (validationError.value) return
  window.open(prHref.value, '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <UiModal :open="open" title="提交插件（发起 GitHub PR）" wide @close="emit('close')">
    <div class="submit-layout">
      <div class="submit-form">
        <SFormItem v-if="submittableSources.length > 1" label="目标市场源" for="sub-source">
          <SSelect id="sub-source" v-model="targetSourceId">
            <option v-for="src in submittableSources" :key="src.id" :value="src.id">{{ src.name }}</option>
          </SSelect>
        </SFormItem>

        <div class="submit-grid">
          <SFormItem label="插件 ID" for="sub-id" required>
            <SInput id="sub-id" v-model="draft.id" placeholder="my_plugin" maxlength="41" />
          </SFormItem>
          <SFormItem label="插件名称" for="sub-name" required>
            <SInput id="sub-name" v-model="draft.name" placeholder="我的插件" maxlength="60" />
          </SFormItem>
        </div>

        <SFormItem label="简介" for="sub-summary" required>
          <SInput id="sub-summary" v-model="draft.summary" placeholder="核心能力简介" maxlength="200" />
        </SFormItem>

        <SFormItem label="插件 Git 仓库" for="sub-repo" required>
          <SInput
            id="sub-repo"
            v-model="draft.repo"
            placeholder="https://github.com/owner/sbp-my_plugin.git"
            maxlength="2000"
          />
        </SFormItem>

        <div class="submit-grid">
          <SFormItem label="分支或标签" for="sub-ref">
            <SInput id="sub-ref" v-model="draft.ref" placeholder="main" maxlength="200" />
          </SFormItem>
          <SFormItem label="子目录" for="sub-subdir">
            <SInput id="sub-subdir" v-model="draft.subdir" placeholder="可选" maxlength="300" />
          </SFormItem>
        </div>

        <div class="submit-grid">
          <SFormItem label="作者名称" for="sub-author" required>
            <SInput id="sub-author" v-model="draft.authorName" placeholder="作者昵称" maxlength="60" />
          </SFormItem>
          <SFormItem label="作者 GitHub" for="sub-gh">
            <SInput id="sub-gh" v-model="draft.authorGithub" placeholder="github-id" maxlength="39" />
          </SFormItem>
        </div>

        <div class="submit-grid">
          <SFormItem label="分类" for="sub-category" required>
            <SSelect id="sub-category" v-model="draft.category">
              <option v-for="cat in categories" :key="cat.id" :value="cat.id">{{ cat.label }}</option>
            </SSelect>
          </SFormItem>
          <SFormItem label="开源协议" for="sub-license">
            <SInput id="sub-license" v-model="draft.license" placeholder="MPL-2.0" maxlength="40" />
          </SFormItem>
        </div>

        <SFormItem label="标签" for="sub-tags">
          <SInput id="sub-tags" v-model="draft.tags" placeholder="逗号分隔，如 weather, utility" maxlength="200" />
        </SFormItem>
      </div>

      <div class="submit-preview-pane">
        <div class="submit-preview-head">
          <span class="mono">plugins/{{ draft.id.trim() || 'my_plugin' }}.json</span>
          <SButton size="small" icon="copy" @click="copyJson">复制</SButton>
        </div>
        <pre class="submit-preview mono">{{ previewJson }}</pre>
        <p v-if="validationError" class="submit-error" role="alert">{{ validationError }}</p>
      </div>
    </div>

    <template #footer>
      <SButton @click="emit('close')">关闭</SButton>
      <SButton variant="primary" icon="pr" :disabled="!!validationError" @click="openGitHubPr">
        前往 GitHub 发起 PR
      </SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.submit-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
.submit-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.submit-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.submit-preview-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.submit-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--muted);
}
.submit-preview {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
  color: var(--ink);
  font-size: 11px;
  line-height: 1.65;
  overflow: auto;
  max-height: 360px;
}
.submit-error {
  margin: 0;
  font-size: 12px;
  color: var(--negative);
}
@media (max-width: 760px) {
  .submit-layout,
  .submit-grid {
    grid-template-columns: 1fr;
  }
}
</style>
