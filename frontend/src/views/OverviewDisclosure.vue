<script setup lang="ts">
import UiIcon from '../components/UiIcon.vue'

defineProps<{ title: string; icon: string; label: string; contentId: string }>()
const expanded = defineModel<boolean>({ required: true })

function toggleFromHeader(event: MouseEvent) {
  if (event.target instanceof Element && event.target.closest('a, button')) return
  expanded.value = !expanded.value
}
</script>

<template>
  <SCard
    class="overview-disclosure"
    :class="{ 'is-collapsed': !expanded }"
    :aria-labelledby="contentId + '-title'"
    @click.self="!expanded && (expanded = true)"
  >
    <div class="disclosure-header" @click="toggleFromHeader">
      <div class="disclosure-heading">
        <UiIcon class="disclosure-icon" :name="icon" :size="19" />
        <h2 :id="contentId + '-title'">{{ title }}</h2>
        <slot name="heading" />
      </div>
      <div class="disclosure-actions">
        <slot name="actions" />
        <button
          type="button"
          class="disclosure-toggle"
          :aria-label="(expanded ? '收起' : '展开') + label"
          :aria-controls="contentId"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          <UiIcon name="right" :size="16" />
        </button>
      </div>
    </div>
    <div :id="contentId" class="disclosure-content" :inert="!expanded" :aria-hidden="!expanded">
      <div class="disclosure-inner">
        <slot />
      </div>
    </div>
  </SCard>
</template>

<style scoped>
.overview-disclosure { padding: 24px 26px 26px; transition: padding .24s ease; }
.overview-disclosure.is-collapsed { padding: 4px 10px; cursor: pointer; }
.disclosure-header, .disclosure-heading, .disclosure-actions { display: flex; align-items: center; }
.disclosure-header { justify-content: space-between; gap: 14px; cursor: pointer; }
.disclosure-heading { min-width: 0; gap: 10px; }
.disclosure-icon { flex-shrink: 0; color: var(--accent); }
.disclosure-heading h2 { margin: 0; overflow-wrap: anywhere; }
.is-collapsed .disclosure-heading h2 { font-size: 13px; }
.disclosure-actions { flex-shrink: 0; gap: 12px; }
.disclosure-toggle { display: inline-grid; place-items: center; width: 28px; height: 28px; padding: 0; border: 0; background: transparent; color: var(--muted); cursor: pointer; }
.disclosure-toggle:hover { color: var(--accent); }
.disclosure-toggle :deep(svg) { transform: rotate(90deg); transition: transform .24s ease; }
.is-collapsed .disclosure-toggle :deep(svg) { transform: none; }
.disclosure-content { display: grid; grid-template-rows: 1fr; opacity: 1; transition: grid-template-rows .24s ease, opacity .24s ease; }
.is-collapsed .disclosure-content { grid-template-rows: 0fr; opacity: 0; }
.disclosure-inner { min-height: 0; overflow: hidden; }
@media (min-width: 1600px) { .overview-disclosure { padding: 28px 30px; } }
@media (max-width: 950px) { .overview-disclosure { padding: 20px; } }
@media (max-width: 700px) {
  .overview-disclosure { padding: 19px 16px; }
  .disclosure-heading { gap: 7px; }
  .disclosure-heading h2 { font-size: 13px; }
}
@media (prefers-reduced-motion: reduce) {
  .overview-disclosure, .disclosure-content, .disclosure-toggle :deep(svg) { transition: none; }
}
</style>
