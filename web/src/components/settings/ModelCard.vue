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
      <span class="label">{{ t('settings_provider') }}</span>
      <div class="control">
        <NSelect v-model:value="form.provider" :options="providerOptions" class="narrow"
          @update:value="chooseProvider" />
      </div>
    </div>
    <div class="row">
      <span class="label">{{ t('settings_model_name') }}</span>
      <div class="control">
        <NAutoComplete v-model:value="form.model" :options="modelOptions" class="narrow"
          :placeholder="modelPlaceholder" />
      </div>
    </div>
    <div v-if="form.provider === 'generic'" class="row">
      <span class="label">{{ t('settings_base_url') }}</span>
      <div class="control"><NInput v-model:value="form.base_url" class="narrow" /></div>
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
import { NAutoComplete, NButton, NInput, NSelect, useMessage } from 'naive-ui'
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
const form = reactive({ provider: 'deepseek', model: '', base_url: '', api_key: '' })

const presets = computed(() => props.llm?.presets || [])
const providerOptions = computed(() => presets.value.map((item) => ({ label: item.label, value: item.id })))
// The model is typed, not chosen from a list: vendors ship new names faster than any preset can
// follow, and a closed list turns "my model is not there" into a dead end. The presets below the
// input are suggestions the user can click to fill.
const modelOptions = computed(() => {
  const preset = presets.value.find((item) => item.id === form.provider)
  return (preset?.models || []).map((name) => ({ label: name, value: name }))
})
const modelPlaceholder = computed(() => modelOptions.value[0]?.value || '')

const fill = (value) => {
  if (!value) return
  form.provider = value.provider || 'generic'
  form.model = value.model || ''
  form.base_url = value.base_url || ''
  form.api_key = ''
}

watch(() => props.llm, fill, { immediate: true })

const chooseProvider = (id) => {
  const preset = presets.value.find((item) => item.id === id)
  const models = preset?.models || []
  // Switching providers keeps a deliberate custom model only when the new preset serves it.
  // The custom provider has no preset list, so the typed model must survive the switch.
  if (models.length && !models.includes(form.model)) form.model = models[0]
}

const resultText = computed(() => {
  const result = testResult.value
  return result ? `${t('settings_test_ok')} · ${result.latency_ms}ms` : ''
})

const payload = () => ({
  llm: {
    provider: form.provider,
    model: form.model.trim(),
    base_url: form.provider === 'generic' ? form.base_url.trim() : null,
    api_key: form.api_key === '' ? null : form.api_key
  }
})

const save = async () => {
  saving.value = true
  try {
    const result = await request.put('/sql_coder/settings', payload())
    form.api_key = ''
    fill(result.llm)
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
