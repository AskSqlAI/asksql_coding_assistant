<template>
  <NModal :show="show" preset="card" :title="editing ? t('settings_edit_connection') : t('settings_add_connection')"
    class="conn-dialog" :style="{ width: 'min(560px, 94vw)' }" :bordered="false" :mask-closable="false"
    @update:show="(value) => emit('update:show', value)">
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
    <template #footer>
      <div class="footer">
        <NButton text type="primary" :loading="testing" @click="test">{{ t('settings_test') }}</NButton>
        <span v-if="testResult" class="test-result">{{ testText }}</span>
        <span class="spacer"></span>
        <NButton @click="emit('update:show', false)">{{ t('sql_coder_cancel') }}</NButton>
        <NButton type="primary" :loading="saving" @click="save">{{ t('settings_save') }}</NButton>
      </div>
    </template>
    <ErrorDialog v-model:show="errorVisible" :code="errorInfo.code" :message="errorInfo.message" />
  </NModal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { NButton, NInput, NModal, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'
import ErrorDialog from '@/components/settings/ErrorDialog.vue'

const props = defineProps({
  show: { type: Boolean, default: false },
  connection: { type: Object, default: null }
})
const emit = defineEmits(['update:show', 'saved'])

const { t } = useI18n()
const message = useMessage()
const DIALECTS = ['mysql', 'postgresql', 'sqlite']
const saving = ref(false)
const testing = ref(false)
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
    emit('saved', saved)
    emit('update:show', false)
  } catch (error) {
    message.error(error.message)
  } finally { saving.value = false }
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
.footer { display: flex; align-items: center; gap: 10px; }
.footer .spacer { flex: 1; }
.test-result { font-size: 12px; color: #177a4c; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
