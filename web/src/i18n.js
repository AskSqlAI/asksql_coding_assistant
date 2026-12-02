import { createI18n } from 'vue-i18n'
import enUS from './locales/en-US.json'
import zhCN from './locales/zh-CN.json'

// Keys mirror the reference project with one-to-one EN/ZH entries; the UI defaults to English and stores the choice in localStorage.
export const LOCALES = [
  { value: 'en-US', label: 'EN' },
  { value: 'zh-CN', label: '中文' }
]

const STORAGE_KEY = 'coder_ui_lang'
const stored = typeof localStorage === 'undefined' ? '' : localStorage.getItem(STORAGE_KEY)
const initial = LOCALES.some((item) => item.value === stored) ? stored : 'en-US'

const i18n = createI18n({
  legacy: false,
  locale: initial,
  fallbackLocale: 'en-US',
  messages: { 'en-US': enUS, 'zh-CN': zhCN }
})

export const setLocale = (value) => {
  i18n.global.locale.value = value
  localStorage.setItem(STORAGE_KEY, value)
  document.documentElement.lang = value
}

document.documentElement.lang = initial

export default i18n
