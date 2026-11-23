<template>
  <span class="lang-switch" role="group" aria-label="Language">
    <button v-for="item in LOCALES" :key="item.value" type="button" :class="{ on: locale === item.value }"
      @click="choose(item.value)">{{ item.label }}</button>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { LOCALES, setLocale } from '@/i18n.js'

const { locale } = useI18n()
const current = computed(() => locale.value)
const choose = (value) => { if (value !== current.value) setLocale(value) }
</script>

<style scoped>
.lang-switch { display: inline-flex; background: #eef1f6; border-radius: 7px; padding: 2px; gap: 2px; }
.lang-switch button { border: 0; background: transparent; color: #5c6678; font: inherit; font-size: 11.5px;
  padding: 3px 8px; border-radius: 5px; cursor: pointer; line-height: 1.4; }
.lang-switch button.on { background: #fff; color: #0d4ea8; font-weight: 500; box-shadow: 0 1px 2px rgba(24, 43, 90, .12); }
</style>
