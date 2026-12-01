<template>
  <nav class="app-rail">
    <button v-for="item in items" :key="item.key" type="button" class="unit"
      :class="{ on: item.active }" @click="item.action">
      <span class="glyph" v-html="item.icon"></span>
      <span class="label">{{ t(item.label) }}</span>
    </button>
    <div class="spacer"></div>
    <div class="avatar">C</div>
  </nav>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { openStructureWindow } from '@/utils/structureWindow.js'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const ICONS = {
  home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-5v-6H10v6H5a1 1 0 0 1-1-1z"></path></svg>',
  settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"></path></svg>',
  structure: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="6" height="4" rx="0.5"></rect><rect x="14" y="9" width="6" height="4" rx="0.5"></rect><rect x="14" y="17" width="6" height="4" rx="0.5"></rect><path d="M7 7v12h7"></path><path d="M7 11h7"></path></svg>'
}

const items = computed(() => [
  { key: 'home', label: 'rail_home', icon: ICONS.home, active: route.name === 'list' || route.name === 'workspace',
    action: () => router.push({ name: 'list' }) },
  { key: 'settings', label: 'rail_settings', icon: ICONS.settings, active: route.name === 'settings',
    action: () => router.push({ name: 'settings' }) },
  { key: 'structure', label: 'rail_structure', icon: ICONS.structure, active: false, action: () => openStructureWindow() }
])
</script>

<style scoped>
.app-rail {
  width: 82px; flex: 0 0 82px; padding: 10px 5px; box-sizing: border-box;
  display: flex; flex-direction: column; align-items: center; gap: 10px;
}
.unit {
  width: 52px; padding: 6px 5px; border: 0; background: transparent; cursor: pointer;
  border-radius: 12px; display: flex; flex-direction: column; align-items: center; gap: 3px;
  color: #6b7280; font: inherit; transition: background .2s ease;
}
.unit:hover, .unit.on { background: rgba(70, 96, 255, .12); }
.unit.on { color: #4660ff; }
.glyph :deep(svg) { width: 25px; height: 25px; display: block; }
.label { font-size: 12px; line-height: 1.2; text-align: center; }
.spacer { flex: 1; }
.avatar {
  width: 34px; height: 34px; border-radius: 50%; background: #dfe6ff; color: #4362e8;
  display: grid; place-items: center; font-size: 12px; font-weight: 500;
}
</style>
