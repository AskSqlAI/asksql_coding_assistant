<template>
  <NConfigProvider :locale="naiveLocale" :date-locale="naiveDateLocale" :theme-overrides="theme">
    <NMessageProvider>
      <div class="app-shell" :class="{ 'app-shell--standalone': route.meta.standalone }">
        <AppRail v-if="!route.meta.standalone" />
        <div class="app-main">
          <router-view />
        </div>
      </div>
    </NMessageProvider>
  </NConfigProvider>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import AppRail from '@/components/AppRail.vue'
import { NConfigProvider, NMessageProvider, dateEnUS, dateZhCN, enUS, zhCN } from 'naive-ui'

const { locale } = useI18n()
const route = useRoute()
// Keep the component library locale in sync with the interface so dates and empty states match.
const naiveLocale = computed(() => (locale.value === 'zh-CN' ? zhCN : enUS))
const naiveDateLocale = computed(() => (locale.value === 'zh-CN' ? dateZhCN : dateEnUS))

const theme = {
  common: {
    primaryColor: '#1875ff',
    primaryColorHover: '#3d8bff',
    primaryColorPressed: '#0d4ea8',
    primaryColorSuppl: '#1875ff',
    borderRadius: '8px',
    fontFamily: 'SourceHanSansCN, "Source Han Sans CN", "Microsoft YaHei", system-ui, sans-serif'
  }
}
</script>

<style>
html, body, #app { height: 100%; }
body { margin: 0; padding: 0; background: #F3F5FB; overflow: hidden; }
* { font-family: SourceHanSansCN, "Source Han Sans CN", "Microsoft YaHei", system-ui, sans-serif; }
.n-config-provider, .n-message-provider { height: 100%; }
.app-shell { height: 100vh; padding: 10px; box-sizing: border-box; overflow: hidden;
  display: flex; }
.app-shell--standalone { padding: 0; }
.app-main { flex: 1; min-width: 0; height: 100%; }
</style>
