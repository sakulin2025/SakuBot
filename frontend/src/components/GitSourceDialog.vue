<script setup lang="ts">
import { computed, ref, reactive, onMounted } from 'vue'
import { api, formatDate } from '../api'
import { waitOperation } from '../systemOperations'
import { useConsole } from '../stores/console'
import type { GitMode, PluginSource, PluginGitCheck } from '../types'
import UiModal from './UiModal.vue'
import UiBadge from './UiBadge.vue'

const props = defineProps<{ name: string; initial: PluginSource }>()
const emit = defineEmits<{ close: [] }>()
const store = useConsole()
const source = ref(props.initial)
const endpoint = 'plugins/' + props.name + '/git-'
const labels: Record<GitMode, string> = {
  official: '官方源',
  dev: '开发源',
  custom: '自定义源',
  marketplace: '插件市场',
}
const relations = {
  ahead: '目标领先',
  same: '版本相同',
  behind: '目标落后',
  diverged: '已分叉',
  unrelated: '无共同历史',
  unknown: '关系未知',
}
const draft = reactive({ url: '', ref: '', subdir: '' })
const editing = ref(false)
const checking = ref(false)
const updating = ref(false)
const error = ref('')
const check = ref<PluginGitCheck>()
const prompt = ref<'warning' | 'confirm' | 'remove' | 'unbind'>()
const unbindConfirmed = ref(false)
type Target = { mode: GitMode; url?: string; ref?: string; subdir?: string }
const target = ref<Target>()
const busy = computed(() => checking.value || updating.value)
const isMarketplace = computed(() => Boolean(source.value.marketplace))
const canUpdate = computed(
  () =>
    check.value &&
    (target.value ||
      check.value.relation !== 'same' ||
      check.value.sdk_changed ||
      check.value.local_modified),
)
let generation = 0

function releaseLabel(item?: PluginSource['marketplace']) {
  return (item?.version || '未知') + (item?.revision ? ' · r' + item.revision : '')
}

function edit() {
  generation++
  checking.value = false
  const item = target.value?.url
    ? { ...draft, ref_kind: '' }
    : source.value.official
      ? source.value.dev
      : source.value
  Object.assign(draft, {
    url: item?.url ?? '',
    ref: item?.ref_kind === 'tag' ? 'refs/tags/' + item.ref : (item?.ref ?? ''),
    subdir: item?.subdir ?? '',
  })
  editing.value = true
  error.value = ''
  check.value = undefined
  target.value = undefined
}

function openUnbind() {
  unbindConfirmed.value = false
  prompt.value = 'unbind'
}

function closePrompt() {
  prompt.value = undefined
  unbindConfirmed.value = false
}

function previewDraft() {
  editing.value = false
  void inspect({ mode: source.value.official ? 'dev' : 'custom', ...draft })
}

async function inspect(next?: Target) {
  const current = ++generation
  target.value = next
  editing.value = false
  check.value = undefined
  error.value = ''
  checking.value = true
  try {
    const result = await api<PluginGitCheck>(endpoint + 'check', {
      method: 'POST',
      body: next ?? {},
      timeout: 420000,
    })
    if (current !== generation) return
    source.value = result.source
    check.value = result
    if (result.warnings.length) prompt.value = 'warning'
  } catch (e) {
    if (current === generation) error.value = e instanceof Error ? e.message : '检查失败'
  } finally {
    if (current === generation) checking.value = false
  }
}

async function submit(
  action: 'update' | 'switch' | 'set-dev' | 'remove-dev' | 'unbind-marketplace',
  body: object,
) {
  if (updating.value) return
  if (action === 'update' || action === 'switch') {
    emit('close')
    try {
      await api(endpoint + action, { method: 'POST', body })
    } catch (e) {
      store.toast(e instanceof Error ? e.message : '提交更新失败', true)
    }
    return
  }
  prompt.value = undefined
  unbindConfirmed.value = false
  updating.value = true
  error.value = ''
  try {
    const receipt = await api<{ operation_id: string }>(endpoint + action, { method: 'POST', body })
    const op = await waitOperation(receipt.operation_id)
    await store.refresh()
    const installed = store.plugins.find((item) => item.name === props.name)?.source
    if (installed) source.value = installed
    if (action === 'unbind-marketplace') {
      store.toast(
        op.result?.branch_resolved
          ? '已解除市场绑定，后续更新将直接检查仓库'
          : '已解除市场绑定，请检查或更换仓库分支',
      )
    } else {
      store.toast(
        op.result?.dependencies_changed
          ? '已更新，依赖声明已变化，建议重启系统'
          : op.result?.commit
            ? '已更新到 ' + (source.value.active === 'marketplace' ? releaseLabel(source.value.marketplace) : op.result.commit.slice(0, 8))
            : 'Git 来源已保存',
      )
    }
    updating.value = false
    await inspect()
  } catch (e) {
    check.value = undefined
    error.value = e instanceof Error ? e.message : '操作失败'
  } finally {
    updating.value = false
  }
}

function update(confirmed = false) {
  if (!check.value || busy.value) return
  if (check.value.warnings.length && !confirmed) {
    prompt.value = 'confirm'
    return
  }
  void submit(target.value ? 'switch' : 'update', {
    ...target.value,
    check_token: check.value.check_token,
    confirm: confirmed,
  })
}
onMounted(() => inspect())
</script>

<template>
  <UiModal open :title="'插件来源 · ' + name" @close="!updating && emit('close')">
    <div class="git-details">
      <div class="git-detail-row">
        <span>当前来源</span>
        <strong>{{ labels[source.active] }}</strong>
      </div>
      <div v-if="source.marketplace" class="git-detail-row">
        <span>市场源</span>
        <span>
          {{ source.marketplace.source_name }}
          <code class="git-sub-code">({{ source.marketplace.package_id || source.marketplace.source_id }})</code>
        </span>
      </div>
      <div v-if="source.active === 'marketplace'" class="git-detail-row">
        <span>当前版本</span>
        <code>{{ releaseLabel(source.marketplace) }}</code>
      </div>
      <template v-else>
        <div class="git-detail-row"><span>仓库</span><code>{{ source.url }}</code></div>
        <div class="git-detail-row">
          <span>{{ source.ref_kind === 'tag' ? '标签' : source.ref_kind === 'commit' ? '提交' : '分支' }}</span>
          <code>{{ source.ref }}</code>
        </div>
        <div v-if="source.subdir" class="git-detail-row"><span>子目录</span><code>{{ source.subdir }}</code></div>
        <div class="git-detail-row"><span>当前提交</span><code>{{ source.commit || '未知' }}</code></div>
      </template>
      <div class="git-detail-row">
        <span>更新时间</span>
        {{ formatDate(source.updated_at) }}
      </div>
      <div class="git-detail-row">
        <span>页面</span>
        <span v-if="source.active === 'marketplace' && source.marketplace?.web?.build === 'sdk'">
          市场构建 · SDK {{ source.marketplace.web.sdk_version }}
        </span>
        <span v-else>{{ source.page?.mode === 'source' ? '本地构建' : source.page?.mode === 'prebuilt' ? '预构建' : '无' }}</span>
      </div>
      <template v-if="!editing">
        <template v-for="mode in ['official', 'dev'] as const" :key="mode">
          <div v-if="mode !== source.active && source[mode]?.url" class="git-detail-row">
            <span>{{ labels[mode] }}</span>
            <code>{{ source[mode]?.url }} · {{ source[mode]?.ref }} {{ source[mode]?.subdir }}</code>
          </div>
        </template>
        <div class="git-check-head">
          <template v-if="isMarketplace && !source.marketplace?.package_id">
            <SButton variant="danger" :disabled="busy" @click="openUnbind">解除市场绑定</SButton>
          </template>
          <template v-else>
            <SButton :disabled="updating" @click="edit">
              {{ !source.official ? '更换仓库或分支' : source.dev ? '编辑开发源' : '添加开发源' }}
            </SButton>
            <SButton v-if="source.active === 'dev'" :disabled="updating" @click="inspect({ mode: 'official' })">
              {{ isMarketplace ? '切回市场版本' : '切回官方源' }}
            </SButton>
            <template v-else-if="source.dev">
              <SButton :disabled="updating" @click="inspect({ mode: 'dev' })">切至开发源</SButton>
              <SButton variant="danger" :disabled="busy" @click="prompt = 'remove'">移除开发源</SButton>
            </template>
          </template>
        </div>
      </template>
      <template v-else>
        <SFormItem label="仓库地址" required>
          <SInput v-model="draft.url" :disabled="busy" maxlength="2000" />
        </SFormItem>
        <SFormItem label="分支、标签或提交">
          <SInput v-model="draft.ref" :disabled="busy" placeholder="默认分支" maxlength="200" />
        </SFormItem>
        <SFormItem label="子目录">
          <SInput v-model="draft.subdir" :disabled="busy" placeholder="自动识别" maxlength="300" />
        </SFormItem>
      </template>
    </div>
    <div v-if="!editing" class="git-check-card">
      <div class="git-check-head">
        <strong>{{ target ? '切换预览' : '更新检查' }}</strong>
        <UiBadge v-if="checking" status="running" label="检查中" />
        <UiBadge
          v-else-if="check"
          :status="check.warnings.length ? 'warning' : 'done'"
          :label="!canUpdate ? '已是最新' : relations[check.relation]"
        />
      </div>
      <template v-if="check">
        <div v-if="check.marketplace" class="git-detail-row">
          <span>检查来源</span>
          <span>插件市场 · {{ check.marketplace.source_name }}</span>
        </div>
        <div v-if="target && !check.marketplace" class="git-detail-row">
          <span>{{ labels[check.target.mode] }}</span>
          <code>{{ check.target.url }} · {{ check.target.ref }} {{ check.target.subdir }}</code>
        </div>
        <div class="git-detail-row">
          <span>{{ check.marketplace ? '目标版本' : '目标提交' }}</span>
          <code>{{ check.marketplace ? releaseLabel(check.marketplace) : check.remote_commit }}</code>
        </div>
        <div v-if="check.ahead !== null" class="git-detail-row">
          <span>目标差异</span>
          领先 {{ check.ahead }} · 落后 {{ check.behind }}
        </div>
        <div class="git-detail-row">
          <span>本地程序</span>
          {{ check.local_modified ? '已修改' : '干净' }}
        </div>
        <p v-if="check.sdk_changed" class="git-warning">
          SDK {{ check.sdk_version || '—' }} → {{ check.current_sdk_version || '—' }}，页面需重新构建
        </p>
        <p v-for="line in check.warnings" :key="line" class="git-warning">{{ line }}</p>
      </template>
    </div>
    <p v-if="error" class="git-message error" role="alert">{{ error }}</p>
    <template #footer>
      <SButton :disabled="updating" @click="emit('close')">关闭</SButton>
      <SButton v-if="editing || target" :disabled="busy" @click="inspect()">取消切换</SButton>
      <template v-if="editing">
        <SButton
          v-if="source.active === 'official' || source.active === 'marketplace'"
          :disabled="busy || !draft.url.trim()"
          @click="submit('set-dev', { ...draft })"
        >
          仅保存
        </SButton>
        <SButton variant="primary" :disabled="busy || !draft.url.trim()" @click="previewDraft">
          检查目标
        </SButton>
      </template>
      <template v-else>
        <SButton :disabled="busy" @click="inspect(target)">检查更新</SButton>
        <SButton variant="primary" :loading="updating" :disabled="busy || !canUpdate" @click="update()">
          {{ target ? '切换并更新' : '拉取更新' }}
        </SButton>
      </template>
    </template>
  </UiModal>
  <UiModal
    :open="!!prompt"
    :title="
      prompt === 'unbind'
        ? '解除市场绑定'
        : prompt === 'remove'
          ? '移除开发源'
          : prompt === 'confirm'
            ? '确认覆盖当前版本'
            : '更新风险'
    "
    @close="!updating && closePrompt()"
  >
    <template v-if="prompt === 'unbind'">
      <div class="git-unbind-box">
        <div class="git-detail-row">
          <span>市场源</span>
          <strong>{{ source.marketplace?.source_name }}（{{ source.marketplace?.source_id }}）</strong>
        </div>
        <p class="git-warning" role="alert">
          解除市场绑定后，插件更新将不再经由插件市场检查审核提交，而是直接从 Git 仓库拉取最新提交（可能包含未经市场审核的代码），且无法自动恢复市场绑定。
        </p>
        <SFormItem label="我已了解风险，确认解除市场绑定"><SCheckbox aria-label="我已了解风险，确认解除市场绑定" v-model="unbindConfirmed" :disabled="updating" /></SFormItem>
      </div>
    </template>
    <p v-else-if="prompt === 'remove'">{{ source.dev?.url }} · {{ source.dev?.ref }}</p>
    <template v-else-if="check">
      <code>{{ source.active === 'marketplace' ? releaseLabel(source.marketplace) : check.commit.slice(0, 8) }} → {{ check.marketplace ? releaseLabel(check.marketplace) : check.remote_commit.slice(0, 8) }}</code>
      <p v-for="line in check.warnings" :key="line" role="alert">{{ line }}</p>
    </template>
    <template #footer>
      <SButton :disabled="updating" @click="closePrompt">{{ prompt === 'warning' ? '知道了' : '取消' }}</SButton>
      <SButton
        v-if="prompt === 'unbind'"
        variant="danger"
        :loading="updating"
        :disabled="updating || !unbindConfirmed"
        @click="submit('unbind-marketplace', { confirm: true })"
      >
        确认解除
      </SButton>
      <SButton v-if="prompt === 'confirm'" variant="danger" @click="update(true)">确认覆盖</SButton>
      <SButton v-if="prompt === 'remove'" variant="danger" @click="submit('remove-dev', {})">
        确认移除
      </SButton>
    </template>
  </UiModal>
</template>

<style scoped>
.git-details,
.git-check-card,
.git-unbind-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.git-check-card {
  margin-top: 18px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface-alt);
}
.git-check-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.git-detail-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  font-size: 12px;
  color: var(--muted);
}
.git-detail-row > span:first-child {
  flex: 0 0 72px;
}
.git-detail-row code {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--ink);
  font-size: 12px;
}
.git-sub-code {
  margin-left: 4px;
  font-size: 11px;
  color: var(--muted);
}
.git-warning {
  margin: 0;
  color: var(--warning);
  font-size: 11px;
  line-height: 1.6;
}
.git-message {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
}
.git-message.error {
  color: var(--negative);
}
.git-check-head {
  flex-wrap: wrap;
}
</style>
