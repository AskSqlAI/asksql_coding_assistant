<template>
  <NModal :show="show" preset="card" :title="title || t('settings_test_failed')"
    :style="{ width: 'min(680px, 94vw)' }" :bordered="false"
    @update:show="(value) => emit('update:show', value)">
    <div v-if="code" class="code">{{ t('settings_error_code') }} · {{ code }}</div>
    <p v-if="localized" class="localized">{{ localized }}</p>
    <pre v-if="detail" class="message">{{ detail }}</pre>
    <template #footer>
      <div class="foot">
        <NButton text type="primary" @click="copy">{{ t('settings_copy') }}</NButton>
        <span class="spacer"></span>
        <NButton @click="emit('update:show', false)">{{ t('settings_close') }}</NButton>
      </div>
    </template>
  </NModal>
</template>

<script setup>
import { computed } from 'vue'
import { NButton, NModal, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  show: { type: Boolean, default: false },
  title: { type: String, default: '' },
  code: { type: String, default: '' },
  message: { type: String, default: '' }
})
const emit = defineEmits(['update:show'])

const { t, te } = useI18n()
const toast = useMessage()

// The code resolves to an i18n message; the raw backend text is kept as supporting detail.
const localized = computed(() => {
  const key = props.code ? `api_err_${props.code}` : ''
  return key && te(key) ? t(key) : ''
})
const detail = computed(() => (props.message && props.message !== localized.value ? props.message : ''))

const copy = async () => {
  const text = [props.code, localized.value || props.message].filter(Boolean).join('\n')
  try {
    await navigator.clipboard.writeText(text)
    toast.success(t('settings_copied'))
  } catch {
    toast.error(text)
  }
}
</script>

<style scoped>
.code { font-size: 11.5px; color: #666; padding-bottom: 8px; }
.localized { margin: 0; font-size: 12.5px; line-height: 1.6; color: #374151; }
.message {
  margin: 0; padding: 12px 14px; border-radius: 10px; background: #f7f8fb;
  font-family: "Cascadia Mono", Consolas, "Courier New", monospace;
  font-size: 12px; line-height: 1.6; color: #374151;
  white-space: pre-wrap; word-break: break-word; max-height: 360px; overflow: auto;
}
.foot { display: flex; align-items: center; gap: 10px; }
.foot .spacer { flex: 1; }
</style>
