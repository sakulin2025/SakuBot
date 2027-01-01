<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import UiBadge from './UiBadge.vue'
import type { PluginSource, MarketplacePlugin } from '../types'
import { api } from '../api'
import { useConsole } from '../stores/console'
const props = defineProps<{ name: string; initial: PluginSource }>()
const emit = defineEmits<{ close: [] }>()
const screen = defineModel<'main' | 'convert'>('screen', { required: true })
const store = useConsole()
const base = 'plugins/' + encodeURIComponent(props.name) + '/'
const source = ref(props.initial)
const draft = ref(props.initial.path || '')
const busy = ref(false)
const pending = ref('')
const exitOpen = ref(false)
const clear = ref(false)
const items = ref<MarketplacePlugin[]>([])
const selection = ref('')
const target = computed(() => items.value.find((p) => p.source_id + '/' + p.package_id === selection.value))
const bound = computed(() => Boolean(source.value.path))
async function perform(fn: () => Promise<void>): Promise<boolean> {
  if (busy.value) return false
  busy.value = true
  try {
    await fn()
    return true
  } catch (e) {
    store.toast(e instanceof Error ? e.message : '操作失败', true)
    return false
  } finally {
    busy.value = false
    pending.value = ''
  }
}
async function load() {
  source.value = await api<PluginSource>(base + 'development')
  draft.value = source.value.path || ''
}
onMounted(() => perform(load))
function choose() {
  return perform(async () => {
    items.value = await api<MarketplacePlugin[]>(base + 'marketplace-candidates', { timeout: 30000 })
    if (!items.value.length) {
      store.toast('暂无可转换的兼容市场包', true)
      return
    }
    const first = items.value[0]
    selection.value = items.value.length === 1 ? first.source_id + '/' + first.package_id : ''
    screen.value = 'convert'
  })
}
const completed: Record<string, string> = {
  dev_enable: '已开启开发状态',
  dev_bind: '已绑定源码目录',
  dev_unbind: '已解除源码绑定',
  dev_exit: '已退出开发状态',
}
function submit(action: string, body: Record<string, unknown> = {}) {
  return perform(async () => {
    pending.value = action
    const result = await api<{ operation_id?: string }>(base + 'development/' + action, {
      method: 'POST',
      body,
    })
    if (result?.operation_id) {
      store.toast('已加入系统任务')
      emit('close')
      return
    }
    await load()
    store.toast(completed[action] || '已更新')
  })
}
function toggleDevelopment(enabled: boolean) {
  if (busy.value) return
  if (enabled) {
    void submit('dev_enable')
    return
  }
  clear.value = false
  exitOpen.value = true
}
function toggleBind(enabled: boolean) {
  if (busy.value) return
  if (enabled) {
    if (!draft.value.trim()) return
    void submit('dev_bind', { path: draft.value.trim() })
    return
  }
  void submit('dev_unbind')
}
async function confirmExit() {
  const done = await submit('dev_exit', {
    confirm: true,
    clear_data: source.value.marketplace ? clear.value : false,
  })
  if (done) exitOpen.value = false
}
function convert(enter?: boolean) {
  if (target.value)
    void submit('convert_marketplace', {
      source_id: target.value.source_id,
      package_id: target.value.package_id,
      ...(enter === undefined ? {} : { enter_development: enter }),
    })
}
</script>
<template>
  <div class="content">
    <template v-if="screen === 'main'">
      <div class="source-summary">
        <UiBadge
          :status="source.development ? 'warning' : 'neutral'"
          :label="source.development ? '开发中' : '普通'"
        />
        <span v-if="source.marketplace">
          {{ source.marketplace.source_name }} · {{ source.marketplace.version }} r{{
            source.marketplace.revision || 0
          }}
        </span>
        <span v-else>本地插件</span>
      </div>
      <div class="settings-fields">
        <SFormItem
          label="进入开发状态"
          description="如果你是该插件的作者，或者你希望修改这个插件，可以启用这个选项（你需要有办法获取到该插件的源码）。你的配置和数据不会丢失。如果你不确定怎么做，可以去询问你的 Agent"
        >
          <SSwitch
            :model-value="source.development"
            :disabled="busy"
            :loading="pending === 'dev_enable' || pending === 'dev_exit'"
            aria-label="进入开发状态"
            @change="toggleDevelopment"
          />
        </SFormItem>
        <template v-if="source.development">
          <SFormItem
            label="源码目录"
            description="该目录仅支持 /share/ 开头或 /data/workspace/ 开头的目录，如果 SakuBot 运行在容器且源码在容器外部，你可能需要配置容器的 Volume 将源码目录映射到 /share/ 。如果你不确定怎么做，可以去询问你的 Agent"
          >
            <div class="directory-field">
              <div class="directory-control">
                <SInput
                  v-model="draft"
                  placeholder="/share/plugins/…"
                  aria-label="源码目录"
                  :disabled="busy || bound"
                />
                <span class="bind-label">绑定</span>
                <SSwitch
                  :model-value="bound"
                  :disabled="busy || (!bound && !draft.trim())"
                  :loading="pending === 'dev_bind' || pending === 'dev_unbind'"
                  aria-label="绑定源码目录"
                  @change="toggleBind"
                />
              </div>
              <div class="source-status">
                <span v-if="!source.path">未绑定源码</span>
                <UiBadge v-else-if="source.unavailable" status="error" label="源码目录不可用" />
                <UiBadge v-else-if="source.changed" status="warning" label="源码已变化，待编译应用" />
                <span v-else-if="!busy">源码未变化</span>
                <span v-if="source.applied_at">
                  最近应用 · {{ new Date(source.applied_at * 1000).toLocaleString() }} ·
                  {{ source.fingerprint?.slice(0, 12) }}
                </span>
                <span v-if="source.page?.sdk_version">SDK · {{ source.page.sdk_version }}</span>
              </div>
            </div>
          </SFormItem>
          <SFormItem
            label="编译应用"
            description="该操作会编译源码并替换运行中的插件，插件的配置和数据不会丢失"
          >
            <SButton
              variant="primary"
              icon="play"
              :loading="pending === 'dev_apply'"
              :disabled="busy || !source.path || source.unavailable || draft.trim() !== source.path"
              @click="submit('dev_apply')"
            >
              开始
            </SButton>
          </SFormItem>
        </template>
        <SFormItem v-if="!source.marketplace" label="转换为市场插件">
          <SButton :disabled="busy" @click="choose">转换</SButton>
        </SFormItem>
      </div>
    </template>
    <template v-else>
      <div class="settings-fields">
        <SFormItem label="市场来源与发布者">
          <SSelect v-model="selection" aria-label="市场来源与发布者">
            <option value="">选择市场来源与发布者</option>
            <option
              v-for="p in items"
              :key="p.source_id + '/' + p.package_id"
              :value="p.source_id + '/' + p.package_id"
            >
              {{ p.source_name }} ({{ p.source_id }}) · {{ p.package_id }} · {{ p.version }}
            </option>
          </SSelect>
        </SFormItem>
        <SFormItem v-if="source.development" label="保留开发快照并转换">
          <SButton
            :loading="pending === 'convert_marketplace'"
            :disabled="busy || !target"
            @click="convert()"
          >
            转换
          </SButton>
        </SFormItem>
        <template v-else>
          <SFormItem label="绑定并安装发行版">
            <SButton
              :loading="pending === 'convert_marketplace'"
              :disabled="busy || !target"
              @click="convert(false)"
            >
              安装
            </SButton>
          </SFormItem>
          <SFormItem label="绑定并进入开发状态">
            <SButton
              :loading="pending === 'convert_marketplace'"
              :disabled="busy || !target"
              @click="convert(true)"
            >
              进入开发
            </SButton>
          </SFormItem>
        </template>
      </div>
    </template>
    <SDialog :open="exitOpen" title="退出开发状态" @close="!busy && (exitOpen = false)">
      <div class="exit-confirm">
        <span v-if="source.marketplace">将删除当前运行实例并重新下载安装市场发行包。</span>
        <span v-else>解除源码绑定，保留当前运行快照和数据。</span>
        <div class="exit-clear">
          <SFormItem label="清除配置与数据">
            <SCheckbox
              aria-label="清除配置与数据"
              v-model="clear"
              :disabled="busy || !source.marketplace"
            />
          </SFormItem>
        </div>
      </div>
      <template #footer>
        <SButton :disabled="busy" @click="exitOpen = false">取消</SButton>
        <SButton
          variant="danger"
          :loading="pending === 'dev_exit'"
          :disabled="busy"
          @click="confirmExit"
        >
          确认退出
        </SButton>
      </template>
    </SDialog>
  </div>
</template>
<style scoped>
.content {
  display: grid;
  gap: 12px;
  overflow-wrap: anywhere;
  grid-template-columns: minmax(0, 1fr);
}
.source-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 12px;
}
.settings-fields {
  display: grid;
  gap: 0;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  padding: 4px 0;
}
.directory-field {
  display: grid;
  gap: 8px;
  min-width: 0;
}
.directory-control {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.directory-control .s-input {
  flex: 1;
  min-width: 0;
}
.bind-label {
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
}
.source-status {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.5;
}
.exit-confirm {
  display: grid;
  gap: 12px;
  font-size: 13px;
  line-height: 1.6;
}
.exit-clear {
  border-top: 1px solid var(--border);
}
</style>
