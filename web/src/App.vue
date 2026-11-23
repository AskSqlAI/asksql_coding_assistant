<template>
  <NConfigProvider :locale="naiveLocale" :date-locale="naiveDateLocale" :theme-overrides="theme">
    <NMessageProvider>
      <div class="app-shell">
        <router-view />
      </div>
    </NMessageProvider>
  </NConfigProvider>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { NConfigProvider, NMessageProvider, dateEnUS, dateZhCN, enUS, zhCN } from 'naive-ui'

const { locale } = useI18n()
// 组件库语言跟随界面语言，避免日期、空态等内置文案与界面不一致。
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
.app-shell { height: 100vh; padding: 10px; box-sizing: border-box; overflow: hidden; }
</style>
