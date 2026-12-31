<script setup lang="ts">
import { onMounted, ref, computed } from 'vue'
import UiModal from './UiModal.vue'
import UiBadge from './UiBadge.vue'
import type { PluginSource, MarketplacePlugin } from '../types'
import { api } from '../api'
import { useConsole } from '../stores/console'
const props = defineProps<{ name: string; initial: PluginSource }>()
const emit = defineEmits<{ close: [] }>()
const store = useConsole()
const base = 'plugins/' + encodeURIComponent(props.name) + '/'
const source = ref(props.initial)
const draft = ref(props.initial.path || '')
const busy = ref(false)
const screen = ref<'main' | 'exit' | 'convert'>('main')
const clear = ref(false)
const items = ref<MarketplacePlugin[]>([])
const selection = ref('')
const target = computed(() => items.value.find((p) => p.source_id + '/' + p.package_id === selection.value))
async function run(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  try {
    await fn()
  } catch (e) {
    store.toast(e instanceof Error ? e.message : '操作失败', true)
  } finally {
    busy.value = false
  }
}
function refresh() {
  return run(async () => {
    source.value = await api<PluginSource>(base + 'development')
    draft.value = source.value.path || ''
  })
}
onMounted(refresh)
function confirmExit() {
  clear.value = false
  screen.value = 'exit'
}
function choose() {
  return run(async () => {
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
function submit(action: string, body: Record<string, unknown> = {}) {
  return run(async () => {
    await api(base + 'development/' + action, { method: 'POST', body })
    store.toast('已加入系统任务')
    emit('close')
  })
}
function convert(enter?: boolean) {
  if (target.value)
    submit('convert_marketplace', {
      source_id: target.value.source_id,
      package_id: target.value.package_id,
      ...(enter === undefined ? {} : { enter_development: enter }),
    })
}
</script>
<template>
  <UiModal
    open
    :title="screen === 'exit' ? '确认退出开发状态' : screen === 'convert' ? '转换为市场插件' : '开发与发行'"
    @close="emit('close')"
  >
    <div class="content">
      <strong>{{ name }}</strong>
      <template v-if="screen === 'main'">
        <div class="actions">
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
        <template v-if="source.development">
          <SFormItem label="源码目录">
            <SInput v-model="draft" placeholder="/share/plugins/…" :disabled="busy" />
          </SFormItem>
          <div class="actions">
            <SButton
              :disabled="busy || !draft.trim() || draft.trim() === source.path"
              @click="submit('dev_bind', { path: draft.trim() })"
            >
              绑定目录
            </SButton>
            <SButton v-if="source.path" :disabled="busy" @click="submit('dev_unbind')">解除绑定</SButton>
            <SButton v-if="source.path" :disabled="busy" icon="refresh" @click="refresh">检查变化</SButton>
          </div>
          <span v-if="!source.path">未绑定源码</span>
          <UiBadge v-else-if="source.unavailable" status="error" label="源码目录不可用" />
          <UiBadge v-else-if="source.changed" status="warning" label="源码已变化，待编译应用" />
          <span v-else-if="!busy">源码未变化</span>
          <span v-if="source.applied_at">
            最近应用 · {{ new Date(source.applied_at * 1000).toLocaleString() }} ·
            {{ source.fingerprint?.slice(0, 12) }}
          </span>
          <span v-if="source.page?.sdk_version">SDK · {{ source.page.sdk_version }}</span>
          <div class="actions">
            <SButton
              variant="primary"
              :disabled="busy || !source.path || source.unavailable || draft.trim() !== source.path"
              @click="submit('dev_apply')"
            >
              编译应用
            </SButton>
            <SButton
              :disabled="busy"
              @click="confirmExit"
            >
              退出开发状态
            </SButton>
          </div>
        </template>
        <div class="actions" v-else>
          <SButton :disabled="busy" @click="submit('dev_enable')">开启开发状态</SButton>
          <SButton v-if="source.marketplace" :disabled="busy" @click="submit('marketplace_update')">
            更新市场发行包
          </SButton>
        </div>
        <SButton v-if="!source.marketplace" :disabled="busy" @click="choose">转换为市场插件</SButton>
      </template>
      <template v-else-if="screen === 'exit'">
        <template v-if="source.marketplace">
          <strong>将删除当前运行实例并重新下载安装市场发行包。</strong>
          <label class="checkbox-field"><SCheckbox v-model="clear" :disabled="busy" />清除配置与数据</label>
        </template>
        <span v-else>解除源码绑定，保留当前运行快照和数据。</span>
        <SButton :disabled="busy" @click="submit('dev_exit', { confirm: true, clear_data: clear })">
          确认退出
        </SButton>
      </template>
      <template v-else>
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
        <SButton v-if="source.development" :disabled="busy || !target" @click="convert()">
          保留开发快照并转换
        </SButton>
        <template v-else>
          <SButton :disabled="busy || !target" @click="convert(false)">转移配置和数据并立即迁移</SButton>
          <SButton :disabled="busy || !target" @click="convert(true)">转移配置和数据并进入开发状态</SButton>
        </template>
      </template>
    </div>
    <template #footer>
      <SButton @click="screen === 'main' ? emit('close') : (screen = 'main')">
        {{ screen === 'main' ? '关闭' : '取消' }}
      </SButton>
    </template>
  </UiModal>
</template>
<style scoped>
.content {
  display: grid;
  gap: 16px;
  overflow-wrap: anywhere;
  grid-template-columns: minmax(0, 1fr);
}
.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
