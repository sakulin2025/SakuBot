<script setup lang="ts">
import { computed, ref, watch, usePluginHost } from '@sakubot/ui'

const props = defineProps<{
  draft?: { id: string; text: string } | null
  preparationError?: string
  preparing?: boolean
}>()
const emit = defineEmits<{ saved: [] }>()
const host = usePluginHost()
const text = ref('')
const savedText = ref('')
const saving = ref(false)
const error = ref('')
const dirty = computed(() => text.value !== savedText.value)

watch(() => props.draft?.id, () => {
  if (!dirty.value) text.value = props.draft?.text ?? ''
  savedText.value = props.draft?.text ?? ''
}, { immediate: true })

async function save(value: string) {
  saving.value = true
  error.value = ''
  try {
    const result = await host.api<{ feeling_draft: { id: string; text: string } | null }>('feeling', { text: value })
    text.value = savedText.value = result.feeling_draft?.text ?? ''
    emit('saved')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <SCard class="feeling-card">
    <template #header>
      <div class="row">
        <label for="life-feeling">一次性感受植入</label>
        <STag :label="preparing ? '内心正在生成' : draft ? '等待下一次活动' : '未设置'" />
      </div>
    </template>
    <STextarea id="life-feeling" v-model="text" :rows="3" :maxlength="2000"
               :disabled="saving" placeholder="例如：雨停了，空气清凉，心里有一点松快。" />
    <div class="row controls">
      <SButton :disabled="saving || !draft" @click="save('')">清除</SButton>
      <SButton variant="primary" :disabled="saving || !dirty" @click="save(text)">保存</SButton>
    </div>
    <p v-if="error || preparationError" class="error" role="status">{{ error || preparationError }}</p>
  </SCard>
</template>

<style scoped>
.feeling-card { margin: 16px 0; }
.row { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.controls { justify-content: flex-end; margin-top: 12px; }
.error { color: var(--negative); }
</style>
