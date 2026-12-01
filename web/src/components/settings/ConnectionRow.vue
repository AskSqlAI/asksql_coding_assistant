<template>
  <div class="conn-row">
    <div class="mark">{{ mark }}</div>
    <div class="body">
      <div class="name">{{ connection.source_id }}</div>
      <div class="meta">{{ meta }}</div>
      <div v-if="semantic?.exists" class="semantic">{{ semanticText }}</div>
      <div v-if="progress.active" class="progress">
        <span>{{ progress.text }}</span>
        <span class="bar"><i :style="{ width: progress.percent + '%' }"></i></span>
      </div>
    </div>
    <div class="acts">
      <NButton text type="primary" :loading="scanning" @click="scan">
        {{ semantic?.exists ? t('settings_regenerate') : t('settings_generate') }}
      </NButton>
      <NButton text :disabled="!semantic?.exists" @click="preview">{{ t('settings_preview') }}</NButton>
      <NButton text @click="emit('edit', connection)">{{ t('settings_edit') }}</NButton>
      <NPopconfirm @positive-click="remove">
        <template #trigger>
          <NButton text type="error">{{ t('settings_delete') }}</NButton>
        </template>
        {{ t('settings_delete_confirm') }}
      </NPopconfirm>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { NButton, NPopconfirm, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request, streamRequest } from '@/api.js'
import { openStructureWindow } from '@/utils/structureWindow.js'

const props = defineProps({ connection: { type: Object, required: true } })
const emit = defineEmits(['edit', 'changed'])

const { t } = useI18n()
const message = useMessage()
const scanning = ref(false)
const progress = reactive({ active: false, text: '', percent: 0 })

const semantic = computed(() => props.connection.semantic || {})
const mark = computed(() => {
  const dialect = props.connection.dialect || ''
  return { mysql: 'MY', postgresql: 'PG', sqlite: 'SL', mssql: 'MS' }[dialect] || dialect.slice(0, 2).toUpperCase()
})
const meta = computed(() => {
  const item = props.connection
  if (item.dialect === 'sqlite') return `SQLite · ${item.path || ''}`
  const address = [item.host, item.port].filter(Boolean).join(':')
  return [item.dialect, address, item.database].filter(Boolean).join(' · ')
})
const fileName = computed(() => (semantic.value.file || '').split(/[\\/]/).pop())
const generatedAt = computed(() => String(semantic.value.generated_at || '').replace('T', ' ').slice(0, 16))
// 拼成一行再截断：拆成多个 span 时省略号不会生效，长路径会直接压到操作区下面
const semanticText = computed(() => [fileName.value, `${semantic.value.tables} ${t('unit_tables')}`, generatedAt.value]
  .filter(Boolean).join(' · '))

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

const scan = async () => {
  scanning.value = true
  progress.active = true
  progress.percent = 4
  progress.text = t('settings_scan_connect')
  let failure = ''
  try {
    await streamRequest(`/sql_coder/semantic/${encodeURIComponent(props.connection.source_id)}/scan`, {},
      (event) => {
        if (event.type === 'scan.step') {
          progress.text = stepText(event)
          progress.percent = stepPercent(event)
        } else if (event.type === 'scan.error') {
          failure = event.message || event.error_code
        } else if (event.type === 'scan.done') {
          progress.percent = 100
        }
      })
    if (failure) {
      message.error(failure)
    } else {
      emit('changed')
    }
  } catch (error) {
    message.error(error.message)
  } finally {
    scanning.value = false
    progress.active = false
    progress.percent = 0
  }
}

const preview = () => openStructureWindow(props.connection.source_id)

const remove = async () => {
  try {
    const result = await request.del(`/sql_coder/connections/${encodeURIComponent(props.connection.source_id)}`)
    if (result?.disabled) message.warning(t('settings_delete_disabled', { count: result.used_by }))
    emit('changed')
  } catch (error) {
    message.error(error.message)
  }
}
</script>

<style scoped>
.conn-row { display: flex; align-items: center; gap: 12px; padding: 13px 10px; border-radius: 12px; }
.conn-row:hover { background: #f7f8fb; }
.mark {
  width: 30px; height: 30px; border-radius: 9px; background: #eef1ff; color: #4362e8;
  display: grid; place-items: center; flex: 0 0 30px; font-size: 11px;
}
.body { flex: 1; min-width: 0; }
.name { font-size: 13px; color: #333; }
.meta, .semantic {
  font-size: 11.5px; color: #666; padding-top: 3px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.acts { display: flex; align-items: center; gap: 10px; flex: 0 0 auto; font-size: 12px; }
.progress { display: flex; align-items: center; gap: 8px; padding-top: 7px; font-size: 11.5px; color: #666; }
.bar { flex: 0 0 220px; height: 4px; border-radius: 3px; background: #eef0f5; overflow: hidden; }
.bar i { display: block; height: 100%; width: 0; background: #4362e8; transition: width .4s ease; }
</style>
