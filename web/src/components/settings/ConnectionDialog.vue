<template>
  <NModal :show="show" preset="card" :title="editing ? t('settings_edit_connection') : t('settings_add_connection')"
    class="conn-dialog" :style="{ width: 'min(560px, 94vw)' }" :bordered="false" :mask-closable="false"
    :closable="!saving" @update:show="(value) => emit('update:show', value)">
    <div class="form">
      <label>
        <span>{{ t('settings_source_id') }}</span>
        <NInput v-model:value="form.source_id" :disabled="editing" />
      </label>
      <label>
        <span>{{ t('settings_dialect') }}</span>
        <div class="seg">
          <button v-for="option in DIALECTS" :key="option" type="button"
            :class="{ on: form.dialect === option }" @click="chooseDialect(option)">{{ option }}</button>
        </div>
      </label>
      <template v-if="form.dialect === 'sqlite'">
        <label>
          <span>{{ t('settings_path') }}</span>
          <NInput v-model:value="form.path" />
        </label>
      </template>
      <template v-else>
        <label class="pair">
          <span>{{ t('settings_host') }}</span>
          <div class="inline">
            <NInput v-model:value="form.host" />
            <NInput v-model:value="form.port" class="port" />
          </div>
        </label>
        <label>
          <span>{{ t('settings_database') }}</span>
          <NInput v-model:value="form.database" />
        </label>
        <label>
          <span>{{ t('settings_username') }}</span>
          <NInput v-model:value="form.username" />
        </label>
        <label>
          <span>{{ t('settings_password') }}</span>
          <NInput v-model:value="form.password" type="password" show-password-on="click"
            :placeholder="editing && connection?.has_password ? '••••••' : ''" />
        </label>
      </template>
    </div>
    <div v-if="progressText" class="progress-row">
      <span class="progress-text">{{ progressText }}</span>
      <span class="progress-bar"><i :style="{ width: progressPercent + '%' }"></i></span>
    </div>
    <template #footer>
      <div class="footer">
        <NButton text type="primary" :loading="testing" :disabled="saving" @click="test">{{ t('settings_test') }}</NButton>
        <span v-if="!progressText && testResult" class="test-result">{{ testText }}</span>
        <span class="spacer"></span>
        <NButton :disabled="saving" @click="emit('update:show', false)">{{ t('sql_coder_cancel') }}</NButton>
        <NButton type="primary" :loading="saving" @click="save">{{ t('settings_save_generate') }}</NButton>
      </div>
    </template>
    <ErrorDialog v-model:show="errorVisible" :code="errorInfo.code" :message="errorInfo.message" />
  </NModal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { NButton, NInput, NModal } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request, streamRequest } from '@/api.js'
import ErrorDialog from '@/components/settings/ErrorDialog.vue'

const props = defineProps({
  show: { type: Boolean, default: false },
  connection: { type: Object, default: null }
})
const emit = defineEmits(['update:show', 'saved'])

const { t } = useI18n()
const DIALECTS = ['mysql', 'postgresql', 'sqlite']
const saving = ref(false)
const testing = ref(false)
const progressText = ref('')
const progressPercent = ref(0)
const testResult = ref(null)
const errorVisible = ref(false)
const errorInfo = reactive({ code: '', message: '' })

const form = reactive({ source_id: '', dialect: 'mysql', host: '', port: '', database: '',
  username: '', password: '', path: '' })
const editing = computed(() => Boolean(props.connection?.source_id))

watch(() => props.show, (visible) => {
  if (!visible) return
  testResult.value = null
  Object.assign(form, {
    source_id: props.connection?.source_id || '',
    dialect: props.connection?.dialect || 'mysql',
    host: props.connection?.host || '',
    port: props.connection?.port ? String(props.connection.port) : '',
    database: props.connection?.database || '',
    username: props.connection?.username || '',
    password: '',
    path: props.connection?.path || ''
  })
})

const chooseDialect = (value) => {
  form.dialect = value
  if (value === 'mysql' && !form.port) form.port = '3306'
  if (value === 'postgresql' && !form.port) form.port = '5432'
}

const payload = () => ({
  source_id: form.source_id.trim(),
  dialect: form.dialect,
  host: form.dialect === 'sqlite' ? null : form.host.trim() || null,
  port: form.dialect === 'sqlite' ? null : (form.port || null),
  database: form.dialect === 'sqlite' ? null : form.database.trim() || null,
  username: form.dialect === 'sqlite' ? null : form.username.trim() || null,
  password: form.password === '' ? null : form.password,
  path: form.dialect === 'sqlite' ? form.path.trim() || null : null
})

// The semantic file is a prerequisite for creating a workspace, so saving the connection writes
// it in the same action. A rescan only runs when the answer could change: new connection, missing
// file, or a field that decides which tables the file describes.
const needsScan = computed(() => {
  if (!editing.value) return true
  if (!props.connection?.semantic?.exists) return true
  const fields = ('dialect host port database path username').split(' ')
  return fields.some((field) => String(props.connection?.[field] ?? '') !== String(form[field] ?? ''))
})

const stepText = (event) => {
  if (event.step === 'connect') return t('settings_scan_connect')
  if (event.step === 'tables') return `${t('settings_scan_tables')} · ${event.done}`
  if (event.step === 'columns') return `${t('settings_scan_columns')} · ${event.done}/${event.total}`
  return t('settings_scan_write')
}
const stepPercent = (event) => {
  if (event.step === 'connect') return 8
  if (event.step === 'tables') return 36
  if (event.step === 'columns') return 36 + 54 * (event.total ? event.done / event.total : 1)
  return 96
}

const scanSemantic = async (sourceId) => {
  let failure = ''
  progressText.value = t('settings_scan_connect')
  progressPercent.value = 4
  await streamRequest(`/sql_coder/semantic/${encodeURIComponent(sourceId)}/scan`, {}, (event) => {
    if (event.type === 'scan.step') {
      progressText.value = stepText(event)
      progressPercent.value = stepPercent(event)
    } else if (event.type === 'scan.error') {
      failure = event.message || event.error_code
    }
  })
  if (failure) {
    const error = new Error(failure)
    error.code = 'SEMANTIC_SCAN_FAILED'
    throw error
  }
}

const testText = computed(() => {
  const result = testResult.value
  return result ? `${t('settings_test_ok')} · ${result.version || ''}`.trim() : ''
})

const test = async () => {
  testing.value = true
  try {
    const result = await request.post('/sql_coder/connections/test', payload())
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

const save = async () => {
  if (!form.source_id.trim()) return
  saving.value = true
  try {
    const body = payload()
    const saved = editing.value
      ? await request.put(`/sql_coder/connections/${encodeURIComponent(props.connection.source_id)}`, body)
      : await request.post('/sql_coder/connections', body)
    // The dialog stays open for the scan and reports each step: on a remote catalog it takes
    // minutes, and closing here would leave the user watching a row with no readable progress.
    if (needsScan.value) await scanSemantic(saved.source_id)
    emit('saved', saved)
    emit('update:show', false)
  } catch (error) {
    errorInfo.code = error.code || ''
    errorInfo.message = error.message
    errorVisible.value = true
  } finally { saving.value = false; progressText.value = ''; progressPercent.value = 0 }
}
</script>

<style scoped>
.form { display: flex; flex-direction: column; gap: 12px; }
.form label { display: flex; flex-direction: column; gap: 6px; }
.form label > span { font-size: 12px; color: #374151; }
.inline { display: flex; gap: 8px; }
.inline .port { width: 110px; flex: 0 0 110px; }
.seg { display: flex; gap: 6px; }
.seg button {
  height: 30px; padding: 0 14px; border: 0; border-radius: 8px; cursor: pointer;
  background: #f7f8fb; color: #666; font: inherit; font-size: 12px;
}
.seg button.on { background: #e7ecff; color: #4362e8; font-weight: 500; }
.progress-row { display: flex; align-items: center; gap: 10px; padding: 12px 0 2px; }
.progress-text { font-size: 12px; color: #374151; white-space: nowrap; }
.progress-bar { flex: 1; height: 4px; border-radius: 3px; background: #eef0f5; overflow: hidden; }
.progress-bar i { display: block; height: 100%; width: 0; background: #4362e8; transition: width .4s ease; }
.footer { display: flex; align-items: center; gap: 10px; }
.footer .spacer { flex: 1; }
.test-result { font-size: 12px; color: #177a4c; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
