<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
export interface TabItem {
  value: string
  label: string
  count?: number
  disabled?: boolean
  separatorBefore?: boolean
}
const props = defineProps<{ modelValue: string; items: TabItem[]; variant?: 'underline' | 'segmented'; sticky?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: string]; change: [value: string] }>()
const uid = useId()
const nav = ref<HTMLElement>()
const indicator = ref({ width: '0px', transform: 'translateX(0)' })
const activeTab = computed(() => props.items.find(item => item.value === props.modelValue))
const tabStop = computed(() => activeTab.value && !activeTab.value.disabled
  ? activeTab.value.value
  : props.items.find(item => !item.disabled)?.value)
const hasSeparators = computed(() => props.items.some((item, index) => index > 0 && item.separatorBefore))
const segmentedColumns = computed(() => props.items.map((item, index) => index > 0 && item.separatorBefore
  ? 'var(--s-tab-separator-width) var(--s-tab-track)'
  : 'var(--s-tab-track)').join(' '))
let observer: ResizeObserver | undefined
function mobileSpan(index: number) {
  const count = props.items.length
  const firstRow = count <= 4 ? count : Math.floor(count / 2)
  return 12 / Math.min(4, index < firstRow ? firstRow : count - firstRow)
}
function measure() {
  if (props.variant === 'segmented') return
  const active = nav.value?.querySelector<HTMLElement>('[aria-selected="true"]')
  if (active)
    indicator.value = { width: active.offsetWidth + 'px', transform: `translateX(${active.offsetLeft}px)` }
}
function select(value: string) {
  if (value === props.modelValue) return
  emit('update:modelValue', value)
  emit('change', value)
}
function keydown(event: KeyboardEvent) {
  const tabs = props.items.filter((item) => !item.disabled)
  if (!tabs.length) return
  const index = tabs.findIndex((item) => item.value === tabStop.value)
  let next = index
  if (event.key === 'ArrowRight') next = (index + 1) % tabs.length
  else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = tabs.length - 1
  else return
  event.preventDefault()
  const tab = tabs[next]
  if (tab) {
    select(tab.value)
    nextTick(() => document.getElementById(uid + '-' + tab.value)?.focus())
  }
}
watch(
  () => [props.modelValue, props.items],
  () => nextTick(measure),
  { deep: true },
)
onMounted(() => {
  measure()
  observer = new ResizeObserver(measure)
  if (nav.value) observer.observe(nav.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>
<template>
  <div class="s-tabs" :class="{ 's-tabs--sticky-bar': sticky && !$slots.default }">
    <div ref="nav" class="s-tab-nav" :class="{ 's-tab-nav--segmented': variant === 'segmented', 's-tab-nav--divided': hasSeparators, 's-tab-nav--sticky': sticky && $slots.default }"
      :style="variant === 'segmented' ? { '--s-tab-columns': segmentedColumns } : undefined" role="tablist" @keydown="keydown">
      <template v-for="(item, index) in items" :key="item.value">
        <span v-if="index > 0 && item.separatorBefore" class="s-tab-separator" aria-hidden="true" />
        <button
          :id="uid + '-' + item.value"
          type="button"
          class="s-tab"
          :style="variant === 'segmented' && !hasSeparators ? { '--s-tab-mobile-span': mobileSpan(index) } : undefined"
          role="tab"
          :aria-selected="activeTab?.value === item.value"
          :aria-controls="$slots.default ? uid + '-panel' : undefined"
          :tabindex="tabStop === item.value ? 0 : -1"
          :disabled="item.disabled"
          @click="select(item.value)"
        >
          {{ item.label }}
          <span v-if="item.count !== undefined" class="s-tab-count">{{ item.count }}</span>
        </button>
      </template>
      <span v-if="variant !== 'segmented'" class="s-tab-indicator" :style="indicator" />
    </div>
    <div
      v-if="$slots.default"
      :id="uid + '-panel'"
      :role="activeTab ? 'tabpanel' : undefined"
      :aria-labelledby="activeTab ? uid + '-' + activeTab.value : undefined"
      class="s-tab-panel"
    >
      <slot :active="modelValue" />
    </div>
  </div>
</template>

<style>
.s-tab:focus-visible {
  outline: 0;
  box-shadow: var(--s-ring);
}
.s-tabs {
  min-width: 0;
}
.s-tab-nav {
  position: relative;
  display: flex;
  gap: 6px;
  align-items: center;
  max-width: 100%;
  overflow-x: auto;
  scrollbar-width: none;
  border-bottom: 1px solid var(--border);
  margin-bottom: 22px;
  padding: 0 2px;
}
.s-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  flex-shrink: 0;
  padding: 13px 18px 15px;
  background: transparent;
  border: 0;
  color: var(--muted);
  font-weight: 550;
  border-radius: 8px 8px 0 0;
  transition:
    color var(--s-motion),
    background var(--s-motion);
  white-space: nowrap;
}
.s-tab:hover {
  color: var(--accent);
  background: var(--accent-soft);
}
.s-tab[aria-selected='true'] {
  color: var(--accent);
}
.s-tab-count {
  font-size: 11px;
  line-height: 18px;
  min-width: 20px;
  padding: 0 6px;
  background: var(--accent-soft);
  border-radius: 6px;
  color: var(--muted);
  transition:
    background var(--s-motion),
    color var(--s-motion);
}
.s-tab[aria-selected='true'] .s-tab-count {
  background: var(--accent-soft);
  color: var(--accent);
}
.s-tab-indicator {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 3px;
  border-radius: 4px 4px 0 0;
  background: var(--accent);
  transition:
    width var(--s-spring),
    transform var(--s-spring);
  pointer-events: none;
}
.s-tab-panel {
  min-width: 0;
}
.s-tab-separator {
  display: grid;
  place-items: center;
  align-self: center;
  flex: 0 0 var(--s-tab-separator-width, 10px);
  height: 18px;
}
.s-tab-separator::before {
  content: '';
  width: 1px;
  height: 100%;
  background: var(--border);
}
.s-tab-nav--segmented {
  --s-tab-separator-width: 10px;
  --s-tab-track: minmax(0, 1fr);
  display: grid;
  grid-template-columns: var(--s-tab-columns, minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 16px;
  padding: 5px;
  background: var(--surface-glass);
  border: 1px solid var(--border);
  border-radius: var(--s-radius);
  box-shadow: var(--shadow);
  backdrop-filter: blur(12px);
}
.s-tab-nav--sticky,
.s-tabs--sticky-bar {
  position: sticky;
  top: calc(var(--topbar-height) + 8px);
  z-index: 10;
}
.s-tab-nav--segmented > .s-tab {
  min-width: 0;
  min-height: 36px;
  padding: 8px 4px;
  border-radius: var(--s-control-radius);
  white-space: normal;
}
.s-tab-nav--segmented > .s-tab[aria-selected='true'] {
  background: var(--accent-soft);
}
.s-tab-nav--segmented.s-tab-nav--divided {
  --s-tab-track: minmax(min-content, 1fr);
}
.s-tab-nav--divided > .s-tab {
  white-space: nowrap;
}
.s-table {
  width: 100%;
  border-spacing: 0;
}
.s-table tbody tr {
  transition: background var(--s-motion);
}
.s-table-empty {
  padding: 50px 20px !important;
  text-align: center;
  color: var(--muted);
}
.s-page-enter-active,
.s-page-leave-active {
  transition:
    opacity 0.16s ease,
    transform 0.16s ease;
}
.s-page-enter-from {
  opacity: 0;
  transform: translateY(7px);
}
.s-page-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
@media (max-width: 900px) {
  .s-tab {
    padding: 12px 13px;
  }
}
@media (max-width: 700px) {
  .s-tab-nav--segmented:not(.s-tab-nav--divided) { grid-template-columns: repeat(12, minmax(0, 1fr)); }
  .s-tab-nav--segmented > .s-tab {
    padding-inline: 2px;
    font-size: 12px;
  }
  .s-tab-nav--segmented:not(.s-tab-nav--divided) > .s-tab {
    grid-column: span var(--s-tab-mobile-span, 4);
  }
}
</style>
