<script setup lang="ts">
import { useId } from 'vue'
import { setThemePalette, themePalette, themePalettes } from '../theme'

const name = useId()
const modes = [
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
] as const
</script>

<template>
  <fieldset class="palette-picker">
    <legend>配色</legend>
    <div class="palette-options">
      <label v-for="palette in themePalettes" :key="palette.value" class="palette-option">
        <input
          type="radio"
          :name="name"
          :value="palette.value"
          :checked="themePalette === palette.value"
          :aria-label="palette.label"
          @change="setThemePalette(palette.value)"
        />
        <span class="palette-card">
          <span class="palette-title">{{ palette.label }}</span>
          <span class="palette-previews" aria-hidden="true">
            <span
              v-for="mode in modes"
              :key="mode.value"
              class="palette-preview"
              :data-palette="palette.value"
              :data-theme="mode.value"
            >
              <span class="palette-swatches"><i></i><i></i><i></i></span>
              {{ mode.label }}
            </span>
          </span>
        </span>
      </label>
    </div>
  </fieldset>
</template>

<style scoped>
.palette-picker {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
.palette-picker legend {
  margin-bottom: 10px;
  padding: 0;
  font-weight: 600;
}
.palette-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.palette-option {
  position: relative;
  cursor: pointer;
}
.palette-option input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}
.palette-card {
  display: grid;
  gap: 8px;
  height: 100%;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--s-radius);
  background: var(--surface);
}
.palette-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-weight: 600;
}
.palette-title::after {
  content: '';
  width: 12px;
  height: 12px;
  border: 1px solid var(--control-border);
  border-radius: 50%;
}
.palette-option:hover .palette-card {
  border-color: var(--control-border);
}
.palette-option input:checked + .palette-card {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.palette-option input:checked + .palette-card .palette-title::after {
  border: 4px solid var(--accent);
  background: var(--surface);
}
.palette-option input:focus-visible + .palette-card {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.palette-previews {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}
.palette-preview {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: var(--s-control-radius);
  background: var(--canvas);
  color: var(--ink);
  font-size: 12px;
  white-space: nowrap;
}
.palette-swatches { display: flex; gap: 4px; }
.palette-swatches i {
  width: 13px;
  height: 13px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--surface);
}
.palette-swatches i:nth-child(2) { background: var(--surface-alt); }
.palette-swatches i:nth-child(3) { background: var(--accent); border-color: var(--accent); }
@media (max-width: 530px) {
  .palette-options { grid-template-columns: minmax(0, 1fr); }
}
</style>
