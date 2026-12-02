<template>
  <nav class="app-rail">
    <button v-for="item in items" :key="item.key" type="button" class="unit"
      :class="{ on: item.active }" @click="item.action">
      <span class="glyph" v-html="item.icon"></span>
      <span class="label">{{ t(item.label) }}</span>
    </button>
    <div class="spacer"></div>
    <div v-for="link in links" :key="link.key" class="unit-wrap">
      <a class="unit" :href="link.href" target="_blank" rel="noopener" :aria-label="t(link.label)">
        <span class="glyph" v-html="link.icon"></span>
        <span class="label">{{ t(link.label) }}</span>
      </a>
      <div class="rail-card">
        <div class="rc-title">{{ t(link.title) }}</div>
        <p class="rc-body">{{ t(link.body) }}</p>
        <a class="rc-link" :href="link.href" target="_blank" rel="noopener">{{ t(link.cta) }}</a>
      </div>
    </div>
    <div class="avatar">C</div>
  </nav>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { openStructureWindow } from '@/utils/structureWindow.js'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const REPOSITORY = 'https://github.com/AskSqlAI/asksql_coding_assistant'
const DOCS = `${REPOSITORY}/blob/master/web/docs`

const ICONS = {
  home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-5v-6H10v6H5a1 1 0 0 1-1-1z"></path></svg>',
  settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"></path></svg>',
  structure: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="6" height="4" rx="0.5"></rect><rect x="14" y="9" width="6" height="4" rx="0.5"></rect><rect x="14" y="17" width="6" height="4" rx="0.5"></rect><path d="M7 7v12h7"></path><path d="M7 11h7"></path></svg>',
  book: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 6.4C10.4 5.1 8.2 4.6 5 4.6v13.2c3.2 0 5.4.5 7 1.8 1.6-1.3 3.8-1.8 7-1.8V4.6c-3.2 0-5.4.5-7 1.8z"></path><path d="M12 6.4v13.2"></path></svg>',
  git: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="6.5" cy="5.5" r="2.3"></circle><circle cx="6.5" cy="18.5" r="2.3"></circle><circle cx="17.5" cy="8.5" r="2.3"></circle><path d="M6.5 7.8v8.4"></path><path d="M17.5 10.8c0 3.3-2.6 4.6-6.2 5.3"></path></svg>'
}

const items = computed(() => [
  { key: 'home', label: 'rail_home', icon: ICONS.home, active: route.name === 'list' || route.name === 'workspace',
    action: () => router.push({ name: 'list' }) },
  { key: 'settings', label: 'rail_settings', icon: ICONS.settings, active: route.name === 'settings',
    action: () => router.push({ name: 'settings' }) },
  { key: 'structure', label: 'rail_structure', icon: ICONS.structure, active: false, action: () => openStructureWindow() }
])

// The guide ships inside the repository, so it is linked rather than bundled: a local file path
// does not open from the browser, and the repository copy matches the version being run.
const links = computed(() => [
  { key: 'manual', label: 'rail_manual', icon: ICONS.book,
    href: `${DOCS}/web-interface-guide${locale.value === 'zh-CN' ? '.zh-CN' : ''}.md`,
    title: 'rail_manual_title', body: 'rail_manual_body', cta: 'rail_manual_link' },
  { key: 'project', label: 'rail_project', icon: ICONS.git, href: REPOSITORY,
    title: 'rail_project_title', body: 'rail_project_body', cta: 'rail_project_link' }
])
</script>

<style scoped>
.app-rail {
  width: 82px; flex: 0 0 82px; padding: 10px 5px; box-sizing: border-box;
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  position: relative; z-index: 5;
}
.unit {
  width: 52px; padding: 6px 0; border: 0; background: transparent; cursor: pointer;
  border-radius: 12px; display: flex; flex-direction: column; align-items: center; gap: 3px;
  color: #6b7280; font: inherit; text-decoration: none; transition: background .2s ease;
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

.unit-wrap { position: relative; }
.rail-card {
  position: absolute; left: 79px; bottom: 0; width: 252px; padding: 14px 16px 13px;
  border-radius: 12px; background: #fff; z-index: 40; text-align: left;
  box-shadow: 0 2px 6px rgba(16, 24, 40, .06), 0 14px 36px rgba(16, 24, 40, .12);
  opacity: 0; visibility: hidden; transform: translateX(-4px);
  transition: opacity .16s ease, transform .16s ease, visibility .16s;
}
.unit-wrap:hover .rail-card, .unit-wrap:focus-within .rail-card {
  opacity: 1; visibility: visible; transform: none;
}
.rc-title { font-size: 13px; font-weight: 500; color: #111827; }
.rc-body { margin: 5px 0 0; font-size: 12.5px; line-height: 1.62; color: #6b7280; }
.rc-link { display: inline-block; margin-top: 9px; font-size: 12px; font-weight: 500;
  color: #4660ff; text-decoration: none; }
.rc-link:hover { text-decoration: underline; }
</style>
