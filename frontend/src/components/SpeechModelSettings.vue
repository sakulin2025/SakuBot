<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, formatDate } from '../api'
import type { ModelEntry, Provider, SpeechKind, SpeechSettings, SpeechStatus } from '../types'
import UiBadge from './UiBadge.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps<{
  tts: boolean
  asr: boolean
  provider?: Provider
  enabled: boolean
  modelId: string
  managedId?: string
  requests: Record<SpeechKind, SpeechStatus | undefined>
  modelDraft: () => Omit<ModelEntry, 'id' | 'effective_context_window' | 'embedding_dimensions' | 'metadata'> & { id?: string }
  configurationChanged: boolean
  revision: string
}>()
const emit = defineEmits<{ tested: [] }>()
const settings = defineModel<SpeechSettings>({ required: true })
const sampleText = ref('你好，这是一条语音合成试听。')
const sampleFile = ref<File | null>(null)
const audioUrl = ref('')
const results = ref<Partial<Record<SpeechKind, {
  message: string
  error?: boolean
  transcript?: string
  elapsedMs?: number
}>>>({})
const running = ref<SpeechKind | ''>('')
let pending: AbortController | undefined
const blocked = computed<SpeechStatus | null>(() => {
  if (!props.enabled) return { state: 'disabled', message: '模型未启用' }
  if (!props.provider) return { state: 'needs_configuration', message: '请选择供应商' }
  if (!props.provider.enabled) return { state: 'disabled', message: '供应商未启用' }
  if (!props.modelId.trim()) return { state: 'needs_configuration', message: '请填写模型 ID' }
  if (props.managedId) {
    const saved = props.requests[props.tts ? 'tts' : 'asr']
    if (saved?.state === 'needs_configuration' || saved?.state === 'disabled') return saved
  }
  return null
})
const status = (kind: SpeechKind): SpeechStatus => {
  if (blocked.value) return blocked.value
  const result = results.value[kind]
  if (result) return { state: result.error ? 'failed' : 'passed', message: result.message }
  return (!props.configurationChanged && props.requests[kind]) ||
    { state: 'untested', message: '当前配置尚未测试' }
}
const statusTones = { passed: 'done', failed: 'failed', disabled: 'disabled', needs_configuration: 'pending_configuration', untested: 'pending' }
const statusLabels = { passed: '测试通过', failed: '测试失败', disabled: '未启用', needs_configuration: '待配置', untested: '未测试' }
const openAiLanguage = computed({
  get: () => settings.value.language === 'auto' ? '' : settings.value.language,
  set: (value: string) => { settings.value.language = value.trim().toLowerCase() || 'auto' },
})

function clearAudio() {
  if (audioUrl.value) URL.revokeObjectURL(audioUrl.value)
  audioUrl.value = ''
}
function reset() {
  pending?.abort()
  pending = undefined
  running.value = ''
  results.value = {}
  clearAudio()
}
watch(() => props.revision, reset, { flush: 'sync' })
onBeforeUnmount(reset)

function readFile(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const data = reader.result
      if (typeof data !== 'string' || !data.includes(',')) {
        reject(new Error('无法读取音频文件'))
        return
      }
      resolve(data.slice(data.indexOf(',') + 1))
    }
    reader.onerror = () => reject(new Error('无法读取音频文件'))
    reader.readAsDataURL(file)
  })
}

async function test(kind: SpeechKind) {
  if (blocked.value || running.value) return
  const controller = new AbortController()
  pending = controller
  running.value = kind
  delete results.value[kind]
  if (kind === 'tts') clearAudio()
  try {
    const model = props.managedId ? { model_id: props.managedId } : { model: props.modelDraft() }
    if (kind === 'tts') {
      const result = await api<{ audio_base64: string; mime: string; elapsed_ms: number }>('models/speech/test', {
        body: { ...model, kind, text: sampleText.value.trim() },
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      const bytes = Uint8Array.from(atob(result.audio_base64), (char) => char.charCodeAt(0))
      audioUrl.value = URL.createObjectURL(new Blob([bytes], { type: result.mime }))
      results.value.tts = { message: '合成成功', elapsedMs: result.elapsed_ms }
    } else {
      const file = sampleFile.value
      if (!file?.size) throw new Error('请选择非空的音频文件')
      const audio_base64 = await readFile(file)
      if (controller.signal.aborted) return
      const result = await api<{ text: string; elapsed_ms: number }>('models/speech/test', {
        body: { ...model, kind, audio_base64, filename: file.name },
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      results.value.asr = { message: '转写成功', transcript: result.text, elapsedMs: result.elapsed_ms }
    }
  } catch (error) {
    if (!controller.signal.aborted) {
      results.value[kind] = { error: true, message: error instanceof Error ? error.message : '语音测试失败' }
    }
  } finally {
    if (pending === controller) {
      pending = undefined
      running.value = ''
      emit('tested')
    }
  }
}
</script>

<template>
  <div class="speech-fields form-stack">
    <section v-if="tts" class="speech-section form-stack" aria-label="语音合成">
      <header class="speech-heading">
        <strong>语音合成（TTS）</strong>
        <UiBadge :status="statusTones[status('tts').state]" :label="statusLabels[status('tts').state]" />
        <span v-if="status('tts').at" class="field-state">{{ formatDate(status('tts').at) }}</span>
      </header>
      <span v-if="!results.tts && ['disabled', 'failed', 'needs_configuration'].includes(status('tts').state)" class="field-state">{{ status('tts').message }}</span>
      <div v-if="!managedId" class="form-row">
        <div class="field">
          <label for="speech-voice">音色</label>
          <SInput id="speech-voice" v-model="settings.voice" placeholder="alloy" maxlength="100" />
        </div>
        <div class="field">
          <label for="speech-format">输出格式</label>
          <SSelect id="speech-format" v-model="settings.format">
            <option value="wav">WAV</option>
            <option value="mp3">MP3</option>
          </SSelect>
        </div>
      </div>
      <div v-if="!managedId" class="field">
        <label for="speech-instruction">朗读风格 <span class="field-state">选填</span></label>
        <SInput id="speech-instruction" v-model="settings.instruction" placeholder="例如：自然、轻快地朗读" maxlength="2000" />
      </div>
      <div class="field">
        <label for="speech-test-text">试听文本</label>
        <SInput id="speech-test-text" v-model="sampleText" maxlength="4000" />
      </div>
      <div class="speech-actions">
        <SButton class="button" type="button" :disabled="!!blocked || !!running || !sampleText.trim()" @click="test('tts')">
          <UiIcon :name="running === 'tts' ? 'loading' : 'play'" :class="{ spinning: running === 'tts' }" :size="15" />
          {{ running === 'tts' ? '正在合成' : '合成试听' }}
        </SButton>
        <span v-if="results.tts" :class="results.tts.error ? 'form-error' : 'field-state'" aria-live="polite">
          {{ results.tts.message }}<template v-if="results.tts.elapsedMs != null"> · {{ results.tts.elapsedMs }} ms</template>
        </span>
      </div>
      <audio v-if="audioUrl" :src="audioUrl" controls aria-label="合成试听结果"></audio>
    </section>

    <section v-if="asr" class="speech-section form-stack" aria-label="语音识别">
      <header class="speech-heading">
        <strong>语音识别（ASR）</strong>
        <UiBadge :status="statusTones[status('asr').state]" :label="statusLabels[status('asr').state]" />
        <span v-if="status('asr').at" class="field-state">{{ formatDate(status('asr').at) }}</span>
      </header>
      <span v-if="!results.asr && ['disabled', 'failed', 'needs_configuration'].includes(status('asr').state)" class="field-state">{{ status('asr').message }}</span>
      <div v-if="!managedId" class="field">
        <label for="speech-language">识别语言</label>
        <SInput id="speech-language" v-model="openAiLanguage" placeholder="自动检测，或填写 zh / en" maxlength="2" pattern="[A-Za-z]{2}" />
      </div>
      <div class="field">
        <label for="speech-test-file">测试音频 <span class="field-state">WAV、MP3</span></label>
        <SInput id="speech-test-file" type="file" accept=".wav,.mp3,audio/wav,audio/mpeg" @change="sampleFile = ($event.target as HTMLInputElement).files?.[0] || null" />
      </div>
      <div class="speech-actions">
        <SButton class="button" type="button" :disabled="!!blocked || !!running || !sampleFile" @click="test('asr')">
          <UiIcon :name="running === 'asr' ? 'loading' : 'file'" :class="{ spinning: running === 'asr' }" :size="15" />
          {{ running === 'asr' ? '正在转写' : '测试转写' }}
        </SButton>
        <span v-if="results.asr" :class="results.asr.error ? 'form-error' : 'field-state'" aria-live="polite">
          {{ results.asr.message }}<template v-if="results.asr.elapsedMs != null"> · {{ results.asr.elapsedMs }} ms</template>
        </span>
      </div>
      <div v-if="results.asr?.transcript" class="transcript" aria-label="识别结果">{{ results.asr.transcript }}</div>
    </section>
  </div>
</template>

<style scoped>
.speech-section {
  padding: 14px;
  border-radius: 8px;
  border: 1px solid var(--border);
}
.speech-heading,
.speech-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.speech-heading strong {
  font-size: 14px;
}
.speech-section audio {
  width: 100%;
  color-scheme: light dark;
}
.transcript {
  padding: 10px;
  max-height: 180px;
  overflow: auto;
  border-radius: 6px;
  border: 1px solid var(--border);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
