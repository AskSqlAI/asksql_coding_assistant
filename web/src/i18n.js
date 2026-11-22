import { createI18n } from 'vue-i18n'
import zhCN from './locales/zh-CN.json'

// 与参考项目同一套中文文案键，界面文字不改写。
export default createI18n({
  legacy: false,
  locale: 'zh-CN',
  fallbackLocale: 'zh-CN',
  messages: { 'zh-CN': zhCN }
})
