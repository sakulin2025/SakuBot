<script setup lang="ts">
import { computed, formatDate, ref, UiModal, usePluginHost } from '@sakubot/ui'
import type { LifePlan } from './types'

const props = defineProps<{ plans: LifePlan[] }>()
const emit = defineEmits<{ saved: [] }>()
const host = usePluginHost()
type PlanDraft = Required<Pick<LifePlan, 'title' | 'guidance' | 'priority' | 'lifetime' | 'daily_limit' | 'min_energy' | 'min_loneliness'>> & {
  id?: string
  start: string
  end: string
  expires_at: string
}
const draft = ref<PlanDraft>()
const deleting = ref<LifePlan>()
const busy = ref(false)
const error = ref('')
const plans = computed(() => [...props.plans].sort((a, b) => b.priority - a.priority))

function expiryTime(value: LifePlan['expires_at']) {
  if (!value) return 0
  if (typeof value === 'number') return value * 1000
  return Date.parse(/(?:z|[+-]\d\d:?\d\d)$/i.test(value) ? value : value + '+08:00')
}

function localInput(value: LifePlan['expires_at']) {
  const timestamp = expiryTime(value)
  if (!timestamp) return ''
  const date = new Date(timestamp)
  const local = new Date(timestamp - date.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 19)
}

function planState(plan: LifePlan) {
  if (plan.lifetime === 'once' && plan.consumed_at) return '已执行'
  const expires = expiryTime(plan.expires_at)
  if (expires && expires <= Date.now()) return '已过期'
  return plan.daily_limit && plan.used_today >= plan.daily_limit ? '今日已达上限' : '可用'
}

function edit(plan?: LifePlan) {
  error.value = ''
  draft.value = {
    id: plan?.id,
    title: plan?.title ?? '',
    guidance: plan?.guidance ?? '',
    priority: plan?.priority ?? 0,
    lifetime: plan?.lifetime ?? 'once',
    daily_limit: plan?.daily_limit ?? 0,
    start: plan?.start ?? '',
    end: plan?.end ?? '',
    expires_at: localInput(plan?.expires_at),
    min_energy: plan?.min_energy ?? 0,
    min_loneliness: plan?.min_loneliness ?? 0,
  }
}

function closeEditor() {
  if (!busy.value) draft.value = undefined
}

function confirmDelete(plan: LifePlan) {
  error.value = ''
  deleting.value = plan
}

function closeDelete() {
  if (!busy.value) deleting.value = undefined
}

async function save() {
  const current = draft.value
  if (!current || busy.value) return
  error.value = ''
  busy.value = true
  try {
    await host.api('plans', {
      ...current,
      action: 'save',
      title: current.title.trim(),
      guidance: current.guidance.trim(),
      expires_at: current.expires_at ? new Date(current.expires_at).toISOString() : '',
    })
    draft.value = undefined
    host.toast('已保存')
    emit('saved')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    busy.value = false
  }
}

async function remove() {
  if (!deleting.value || busy.value) return
  error.value = ''
  busy.value = true
  try {
    await host.api('plans', { action: 'delete', id: deleting.value.id })
    deleting.value = undefined
    host.toast('已删除')
    emit('saved')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section>
    <SCard>
      <template #header><strong>生活计划</strong></template>
      <div v-if="plans.length" class="table-wrap">
        <STable>
          <thead><tr><th>计划</th><th>类型</th><th>优先级</th><th>今日次数</th><th>时段</th><th>有效期截止</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="plan in plans" :key="plan.id">
              <td class="title">{{ plan.title }}</td>
              <td>{{ plan.lifetime === 'once' ? '一次性' : '长期' }}</td>
              <td>{{ plan.priority }}</td>
              <td>{{ plan.used_today ?? 0 }} / {{ plan.daily_limit || '不限' }}</td>
              <td>{{ plan.start || plan.end ? `${plan.start || '—'}–${plan.end || '—'}` : '全天' }}</td>
              <td>{{ formatDate(expiryTime(plan.expires_at) / 1000) }}</td>
              <td><STag :label="planState(plan)" /></td>
              <td class="row-actions">
                <SButton size="small" @click="edit(plan)">编辑</SButton>
                <SButton size="small" @click="confirmDelete(plan)">删除</SButton>
              </td>
            </tr>
          </tbody>
        </STable>
      </div>
      <SEmpty v-else />
    </SCard>

    <div class="floating-actions">
      <SButton variant="primary" @click="edit()">新建计划</SButton>
    </div>

    <UiModal :open="!!draft" :title="draft?.id ? '编辑计划' : '新建计划'" @close="closeEditor">
      <form v-if="draft" id="life-plan-form" @submit.prevent="save">
        <fieldset :disabled="busy">
          <label>
            <span>名称</span>
            <SInput v-model="draft.title" required />
          </label>
          <label>
            <span>活动指引</span>
            <STextarea v-model="draft.guidance" :rows="4" required />
          </label>
          <div class="pair">
            <label>
              <span>类型</span>
              <SSelect v-model="draft.lifetime" aria-label="计划类型">
                <option value="once">一次性</option>
                <option value="permanent">长期</option>
              </SSelect>
            </label>
            <label>
              <span>优先级</span>
              <SInput v-model.number="draft.priority" type="number" step="1" required />
            </label>
            <label>
              <span>每日最多次数（0 为不限）</span>
              <SInput v-model.number="draft.daily_limit" type="number" min="0" step="1" required />
            </label>
            <label><span>时段开始</span><SInput v-model="draft.start" type="time" :required="!!draft.end" /></label>
            <label><span>时段结束</span><SInput v-model="draft.end" type="time" :required="!!draft.start" /></label>
            <label>
              <span>最低精力</span>
              <SInput v-model.number="draft.min_energy" type="number" min="0" max="100" step="1" required />
            </label>
            <label>
              <span>最低孤独感</span>
              <SInput v-model.number="draft.min_loneliness" type="number" min="0" max="100" step="1" required />
            </label>
          </div>
          <label>
            <span>有效期截止</span>
            <SInput v-model="draft.expires_at" type="datetime-local" step="1" />
          </label>
        </fieldset>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </form>
      <template #footer>
        <SButton type="button" :disabled="busy" @click="closeEditor">取消</SButton>
        <SButton type="submit" form="life-plan-form" variant="primary" :loading="busy">保存</SButton>
      </template>
    </UiModal>

    <UiModal :open="!!deleting" title="删除计划" @close="closeDelete">
      <strong>{{ deleting?.title }}</strong>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <template #footer>
        <SButton :disabled="busy" @click="closeDelete">取消</SButton>
        <SButton variant="danger" :loading="busy" @click="remove">删除</SButton>
      </template>
    </UiModal>
  </section>
</template>

<style scoped>
.table-wrap { overflow-x: auto; }
.title { min-width: 100px; overflow-wrap: anywhere; }
.row-actions { white-space: nowrap; }
.row-actions :deep(button) + :deep(button) { margin-left: 8px; }
fieldset { display: grid; gap: 12px; padding: 0; border: 0; margin: 0; min-width: 0; }
.pair { display: grid; gap: 12px 16px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
label { display: grid; gap: 5px; font-size: 13px; }
.error { color: var(--negative); }
@media (max-width: 460px) { .pair { grid-template-columns: minmax(0, 1fr); } }
</style>
