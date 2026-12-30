<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, reactive } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatDate, parseJson } from '../api'
import { useConsole } from '../stores/console'
import PersonaAvatar from '../components/PersonaAvatar.vue'
import UiIcon from '../components/UiIcon.vue'
import UiBadge from '../components/UiBadge.vue'
import UiModal from '../components/UiModal.vue'
import UiEmpty from '../components/UiEmpty.vue'
import type { Persona } from '../types'
defineProps<{ embedded?: boolean }>()
const store = useConsole()
const query = ref('')
const editing = ref(false)
const deleting = ref<Persona | null>(null)
const busy = ref(false)
const avatarInput = ref<HTMLInputElement>()
const avatarBusy = ref(false)
const noticeDefaults = {
  retry_notice: '刚刚开小差了，让我尝试重新集中注意力',
  failure_notice: '没精力理你了…',
  compression_notice: '稍等，脑子太乱了，给我点时间让我整理一下思绪',
}
const noticeFields = [
  ['retry_notice', '模型请求重试提示'],
  ['failure_notice', '模型请求失败提示'],
  ['compression_notice', '上下文压缩提示'],
] as const
const form = reactive({
  ...noticeDefaults,
  id: '',
  name: '',
  prompt: '',
  avatar: '',
  visible_plugins: null as string[] | null,
})
const pluginChoices = computed(() => [
  ...store.plugins.filter((p) => !p.required).map((p) => ({ id: p.name, name: p.label })),
  ...(form.visible_plugins || [])
    .filter((id) => !store.plugins.some((p) => p.name === id))
    .map((id) => ({ id, name: id })),
])
function togglePlugin(id: string, event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  const selected =
    form.visible_plugins === null ? pluginChoices.value.map((p) => p.id) : [...form.visible_plugins]
  form.visible_plugins = checked ? [...new Set([...selected, id])] : selected.filter((item) => item !== id)
}
function toggleAll(event: Event) {
  form.visible_plugins = (event.target as HTMLInputElement).checked ? null : []
}
const items = computed(() => store.personas.filter((p) => (p.name + p.prompt).includes(query.value)))
function edit(p?: Persona) {
  Object.assign(form, {
    id: p?.id || '',
    name: p?.name || '',
    prompt: p?.prompt || '',
    retry_notice: p?.retry_notice ?? noticeDefaults.retry_notice,
    failure_notice: p?.failure_notice ?? noticeDefaults.failure_notice,
    compression_notice: p?.compression_notice ?? noticeDefaults.compression_notice,
    avatar: p?.avatar || '',
    visible_plugins: p?.visible_plugins == null ? null : [...p.visible_plugins],
  })
  editing.value = true
}
async function resizeAvatar(file: File): Promise<string> {
  const source = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('file'))
    reader.readAsDataURL(file)
  })
  const image = await new Promise<HTMLImageElement>((resolve, reject) => {
    const element = new Image()
    element.onload = () => resolve(element)
    element.onerror = () => reject(new Error('image'))
    element.src = source
  })
  const size = 256
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const context = canvas.getContext('2d')
  if (!context) throw new Error('canvas')
  const side = Math.min(image.naturalWidth, image.naturalHeight)
  const sx = (image.naturalWidth - side) / 2
  const sy = (image.naturalHeight - side) / 2
  context.drawImage(image, sx, sy, side, side, 0, 0, size, size)
  let encode = (quality: number) => canvas.toDataURL('image/webp', quality)
  let data = encode(0.86)
  if (!data.startsWith('data:image/webp,')) {
    const fallback = document.createElement('canvas')
    fallback.width = size
    fallback.height = size
    const flat = fallback.getContext('2d')
    if (!flat) throw new Error('canvas')
    flat.fillStyle = '#ffffff'
    flat.fillRect(0, 0, size, size)
    flat.drawImage(image, sx, sy, side, side, 0, 0, size, size)
    encode = (quality: number) => fallback.toDataURL('image/jpeg', quality)
    data = encode(0.86)
  }
  if (data.length > 180000) data = encode(0.65)
  if (data.length > 250000) data = encode(0.45)
  return data
}
async function onAvatarChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
    store.toast('请选择 PNG、JPG 或 WebP 图片', true)
    return
  }
  if (file.size > 10 * 1024 * 1024) {
    store.toast('图片过大，请选择小于 10 MB 的图片', true)
    return
  }
  avatarBusy.value = true
  try {
    form.avatar = await resizeAvatar(file)
  } catch {
    store.toast('头像读取失败', true)
  } finally {
    avatarBusy.value = false
  }
}
async function save() {
  busy.value = true
  try {
    const { avatar, ...body } = form
    await api('personas', { body: avatar.startsWith('/api/') ? body : { ...body, avatar } })
    await store.refresh()
    editing.value = false
    store.toast('已保存')
  } catch {
    store.toast('保存失败', true)
  } finally {
    busy.value = false
  }
}
async function remove() {
  if (!deleting.value) return
  busy.value = true
  try {
    await api('personas/' + encodeURIComponent(deleting.value.id), { method: 'DELETE' })
    await store.refresh()
    deleting.value = null
    store.toast('已删除')
  } catch {
    store.toast('删除失败', true)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <SPageHeader title="人格" floating>
    <SButton class="button primary" @click="edit()">
      <UiIcon name="plus" :size="17" />
      新增人格
    </SButton>
  </SPageHeader>
  <div class="page-toolbar">
    <div class="search-field">
      <UiIcon name="search" :size="17" />
      <SInput v-model="query" placeholder="搜索人格" aria-label="搜索人格" />
    </div>
    <RouterLink v-if="!embedded" to="/agents" class="button">Agent 管理</RouterLink>
  </div>
  <div class="plugin-grid">
    <section v-for="persona in items" :key="persona.id" class="plugin-card">
      <div class="plugin-card-top">
        <span class="plugin-icon" :class="{ 'has-avatar': persona.avatar }">
          <PersonaAvatar :src="persona.avatar" alt="" :size="26" />
        </span>
        <span
          v-if="store.agents.some((a) => a.id === 'main' && a.effective_persona_id === persona.id)"
          class="badge positive"
        >
          主 Agent
        </span>
      </div>
      <h2>{{ persona.name }}</h2>
      <p class="persona-preview">{{ persona.prompt }}</p>
      <div class="plugin-card-bottom">
        <time>{{ formatDate(persona.updated) }}</time>
        <SButton class="button compact" @click="edit(persona)">编辑</SButton>
        <SButton
          class="button compact danger-soft"
          :disabled="
            persona.id === store.agentDefaults.persona_id ||
            store.agents.some((a) => a.effective_persona_id === persona.id)
          "
          @click="deleting = persona"
        >
          删除
        </SButton>
      </div>
    </section>
  </div>
  <UiEmpty v-if="!items.length" />
  <UiModal :open="editing" :title="form.id ? '编辑人格' : '新增人格'" wide @close="editing = false">
    <form id="persona-form" class="form-body" @submit.prevent="save">
      <div class="field">
        <label>头像</label>
        <div class="persona-avatar-field">
          <span class="persona-avatar-preview">
            <PersonaAvatar :src="form.avatar" alt="人格头像预览" :size="28" />
          </span>
          <div class="persona-avatar-actions">
            <input
              ref="avatarInput"
              class="persona-avatar-input"
              type="file"
              accept="image/png,image/jpeg,image/webp"
              @change="onAvatarChange"
            />
            <SButton type="button" :loading="avatarBusy" icon="upload" @click="avatarInput?.click()">
              {{ form.avatar ? '更换头像' : '上传头像' }}
            </SButton>
            <SButton v-if="form.avatar" type="button" variant="text" @click="form.avatar = ''">
              移除头像
            </SButton>
            <span class="persona-avatar-hint">PNG、JPG 或 WebP，自动裁剪压缩为正方形。</span>
          </div>
        </div>
      </div>
      <div class="field">
        <label for="persona-name">名称</label>
        <SInput id="persona-name" v-model="form.name" required maxlength="100" />
      </div>
      <div class="field">
        <label for="persona-prompt">系统提示词</label>
        <STextarea
          id="persona-prompt"
          v-model="form.prompt"
          class="persona-editor"
          required
          maxlength="100000"
          spellcheck="false"
        ></STextarea>
        <span class="character-count">{{ form.prompt.length }}</span>
      </div>
      <div v-for="[key, label] in noticeFields" :key="key" class="field">
        <label :for="key">{{ label }}</label>
        <STextarea :id="key" v-model="form[key]" rows="2" maxlength="2000" />
      </div>
      <div class="field">
        <div class="persona-plugin-heading">
          <label>可见插件</label>
          <label class="check-label">
            <SCheckbox :checked="form.visible_plugins === null" @change="toggleAll" />
            全部插件
          </label>
        </div>
        <div class="persona-plugin-list">
          <label v-for="plugin in pluginChoices" :key="plugin.id" class="persona-plugin-option">
            <span>
              <strong>{{ plugin.name }}</strong>
              <span class="mono">{{ plugin.id }}</span>
            </span>
            <SCheckbox
              :checked="form.visible_plugins === null || form.visible_plugins.includes(plugin.id)"
              @change="togglePlugin(plugin.id, $event)"
            />
          </label>
        </div>
      </div>
    </form>
    <template #footer>
      <SButton class="button" @click="editing = false">取消</SButton>
      <SButton class="button primary" form="persona-form" :disabled="busy">保存</SButton>
    </template>
  </UiModal>
  <UiModal :open="!!deleting" title="删除人格" @close="deleting = null">
    <strong>{{ deleting?.name }}</strong>
    <template #footer>
      <SButton class="button" @click="deleting = null">取消</SButton>
      <SButton class="button danger-soft" :disabled="busy" @click="remove">删除</SButton>
    </template>
  </UiModal>
</template>
