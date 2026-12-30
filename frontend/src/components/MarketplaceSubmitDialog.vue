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
  repo: '',
  commit: '',
  subdir: '',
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

const submissionPayload = computed(() => {
  const payload: Record<string, string> = {
    repo: draft.repo.trim(),
    commit: draft.commit.trim().toLowerCase(),
  }
  const subdir = draft.subdir.trim()
  if (subdir) payload.subdir = subdir
  return payload
})

const previewJson = computed(() => JSON.stringify(submissionPayload.value, null, 2) + '\n')

const validationError = computed(() => {
  const id = draft.id.trim()
  const repo = draft.repo.trim()
  const commit = draft.commit.trim()
  if (!id) return '请输入插件 ID'
  if (!/^[a-z][a-z0-9_]{0,40}$/.test(id)) return '插件 ID 须匹配 ^[a-z][a-z0-9_]{0,40}$'
  if (!/^https:\/\/[^\s?#]+$/i.test(repo)) return '仓库地址须为公开 https:// 链接'
  if (!commit) return '请输入完整的 commit 编号'
  if (!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i.test(commit)) return 'commit 须为 40 位（或 64 位）十六进制哈希'
  return ''
})

const prHref = computed(() => {
  const id = draft.id.trim()
  const src = selectedSource.value
  const repoSlug = src?.registry_repository || props.defaultRepository
  const branch = src?.registry_branch || 'main'
  if (src?.submit_pr_url && !src.registry_repository) {
    return src.submit_pr_url
  }
  const filename = (id || 'my_plugin') + '.json'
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

        <SFormItem label="插件 ID" for="sub-id" required>
          <SInput id="sub-id" v-model="draft.id" placeholder="与 plugin.json 的 name 一致" maxlength="41" />
        </SFormItem>

        <SFormItem label="插件 Git 仓库" for="sub-repo" required>
          <SInput
            id="sub-repo"
            v-model="draft.repo"
            placeholder="https://github.com/owner/sbp-my_plugin.git"
            maxlength="2000"
          />
        </SFormItem>

        <SFormItem label="Commit 编号" for="sub-commit" required>
          <SInput
            id="sub-commit"
            v-model="draft.commit"
            placeholder="40 位完整 Git Commit SHA"
            maxlength="64"
          />
        </SFormItem>

        <SFormItem label="子目录" for="sub-subdir">
          <SInput id="sub-subdir" v-model="draft.subdir" placeholder="可选，多插件仓库填写" maxlength="300" />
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
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
.submit-form {
  display: flex;
  flex-direction: column;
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
  max-height: 320px;
}
.submit-error {
  margin: 0;
  font-size: 12px;
  color: var(--negative);
}
@media (max-width: 760px) {
  .submit-layout {
    grid-template-columns: 1fr;
  }
}
</style>
