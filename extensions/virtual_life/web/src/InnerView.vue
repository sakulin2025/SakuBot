<script setup lang="ts">
import { computed, formatDate, ref, UiModal } from '@sakubot/ui'

const props = defineProps<{ data: any }>()
const note = ref<any>(null)
const guidance = computed(() => props.data.style_guidance)
const experience = computed(() => props.data.last_experience)
const drives: Record<string, string> = { loneliness: '孤独感', sharing: '分享欲', release: '抒发欲' }
const labels: Record<string, string> = {
  tone: '语言',
  pace: '节奏',
  approach: '行事与创作',
  action: '现在要做',
  first_move: '第一步',
  reason: '缘由',
}
const date = (value: number | undefined) => value ? formatDate(value) : '—'
const active = computed(() =>
  props.data.config.inner_enabled && guidance.value && props.data.server_time - guidance.value.at <= 36 * 3600,
)
</script>

<template>
  <div class="life-grid">
    <SCard>
      <template #header>
        <div class="card-head">
          <strong>内心指引</strong>
          <STag :label="!data.config.inner_enabled ? '已停用' : active ? '生效中' : guidance ? '已过期' : '待生成'" />
        </div>
      </template>
      <dl v-if="guidance">
        <template v-for="(label, key) in labels" :key="key">
          <div v-if="guidance.style[key]"><dt>{{ label }}</dt><dd>{{ guidance.style[key] }}</dd></div>
        </template>
        <div><dt>依据经历</dt><dd>{{ guidance.experience.experience || guidance.experience.thought }}</dd></div>
        <div><dt>经历时间</dt><dd>{{ date(guidance.experience.at) }}</dd></div>
        <div><dt>更新时间</dt><dd>{{ date(guidance.at) }}</dd></div>
      </dl>
      <SEmpty v-else />
      <p v-if="data.style_error" class="error">{{ data.style_error }}</p>
    </SCard>
    <SCard>
      <template #header><strong>最近反思</strong></template>
      <template v-if="experience">
        <p>{{ experience.experience || experience.thought }}</p>
        <dl>
          <div v-for="emotion in experience.emotions" :key="emotion.name">
            <dt>{{ emotion.name }} · {{ emotion.intensity }}</dt><dd>{{ emotion.reason || '—' }}</dd>
          </div>
          <div v-for="(label, key) in drives" :key="key"><dt>{{ label }}</dt><dd>{{ experience.drives[key] ?? '—' }}</dd></div>
        </dl>
      </template>
      <SEmpty v-else />
    </SCard>
    <SCard>
      <template #header><strong>兴趣</strong></template>
      <div v-for="row in data.interests" :key="row.id" class="item">
        <div class="card-head"><strong>{{ row.name }}</strong><STag v-if="row.archived" label="已归档" /></div>
        <p v-if="row.question">{{ row.question }}</p>
        <small v-if="row.next_step">{{ row.next_step }}</small>
      </div>
      <SEmpty v-if="!data.interests.length" />
    </SCard>
    <SCard>
      <template #header><strong>认知笔记</strong></template>
      <div v-for="row in data.knowledge" :key="row.id" class="item">
        <div class="card-head"><strong>{{ row.title }}</strong><SButton @click="note = row">详情</SButton></div>
        <small>{{ date(row.at) }} · {{ row.sources.length }} 个来源</small>
      </div>
      <SEmpty v-if="!data.knowledge.length" />
    </SCard>
  </div>
  <UiModal :open="!!note" :title="note?.title || '认知笔记'" wide @close="note = null">
    <dl v-if="note">
      <div><dt>发现</dt><dd>{{ note.finding }}</dd></div>
      <div><dt>理解变化</dt><dd>{{ note.changed_view }}</dd></div>
      <div><dt>来源</dt><dd v-for="url in note.sources" :key="url"><a :href="url" target="_blank" rel="noopener noreferrer">{{ url }}</a></dd></div>
    </dl>
  </UiModal>
</template>

<style scoped>
.life-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin: 20px 0; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
dl { margin: 0; }
dl div, .item { padding: 10px 0; border-bottom: 1px solid var(--border); }
dt, small { color: var(--muted); font-size: 12px; }
dd, p { margin: 5px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.6; }
.error { color: var(--negative); }
@media (max-width: 750px) { .life-grid { grid-template-columns: 1fr; } }
</style>
