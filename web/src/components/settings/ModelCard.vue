<template>
  <section class="card">
    <header class="card-head">
      <span class="title">{{ t('settings_model') }}</span>
      <span class="spacer"></span>
      <span v-if="testResult" class="result">{{ resultText }}</span>
      <NButton text :loading="testing" @click="test">{{ t('settings_test') }}</NButton>
      <NButton text type="primary" :loading="saving" @click="save">{{ t('settings_save') }}</NButton>
    </header>
    <div class="row">
      <span class="label">{{ t('settings_base_url') }}</span>
      <div class="control"><NInput v-model:value="form.base_url" /></div>
    </div>
    <div class="row">
      <span class="label">{{ t('settings_model_name') }}</span>
      <div class="control"><NInput v-model:value="form.model" class="narrow" /></div>
    </div>
    <div class="row">
      <span class="label">{{ t('settings_api_key') }}</span>
      <div class="control">
        <NInput v-model:value="form.api_key" type="password" show-password-on="click" class="narrow"
          :placeholder="llm?.has_key ? `••••${llm.key_hint || ''}` : ''" />
      </div>
    </div>
    <ErrorDialog v-model:show="errorVisible" :code="errorInfo.code" :message="errorInfo.message" />
  </section>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { NButton, NInput, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'
import ErrorDialog from '@/components/settings/ErrorDialog.vue'

const props = defineProps({ llm: { type: Object, default: null } })
const emit = defineEmits(['saved'])

const { t } = useI18n()
const message = useMessage()
const saving = ref(false)
const testing = ref(false)
const testResult = ref(null)
const errorVisible = ref(false)
const errorInfo = reactive({ code: '', message: '' })
const form = reactive({ base_url: '', model: '', api_key: '' })

watch(() => props.llm, (value) => {
  if (!value) return
  form.base_url = value.base_url || ''
  form.model = value.model || ''
  form.api_key = ''
}, { immediate: true })

const resultText = computed(() => {
  const result = testResult.value
  return result ? `${t('settings_test_ok')} · ${result.latency_ms}ms` : ''
})

const payload = () => ({
  llm: {
    base_url: form.base_url.trim(),
    model: form.model.trim(),
    api_key: form.api_key === '' ? null : form.api_key
  }
})

const save = async () => {
  saving.value = true
  try {
    const result = await request.put('/sql_coder/settings', payload())
    form.api_key = ''
    emit('saved', result.llm)
    message.success(t('settings_saved'))
  } catch (error) {
    message.error(error.message)
  } finally { saving.value = false }
}

const test = async () => {
  testing.value = true
  testResult.value = null
  try {
    const result = await request.post('/sql_coder/settings/test', payload())
    if (result.ok) {
      testResult.value = result
    } else {
      testResult.value = null
      errorInfo.code = result.error_code || ''
      errorInfo.message = result.message || ''
      errorVisible.value = true
    }
  } catch (error) {
    errorInfo.code = ''
    errorInfo.message = error.message
    errorVisible.value = true
  } finally { testing.value = false }
}
</script>

<style scoped>
.card { background: #fff; border-radius: 16px; padding: 18px 20px 8px; }
.card-head { display: flex; align-items: center; gap: 12px; padding-bottom: 6px; }
.title { font-size: 14px; font-weight: 500; color: #333; }
.spacer { flex: 1; }
.result { font-size: 12px; color: #177a4c; max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row { display: flex; align-items: center; gap: 14px; padding: 11px 2px; }
.row + .row { border-top: 1px solid #eceef3; }
.label { flex: 0 0 150px; font-size: 12.5px; color: #374151; }
.control { flex: 1; display: flex; align-items: center; gap: 8px; min-width: 0; }
.narrow { max-width: 340px; }
</style>
