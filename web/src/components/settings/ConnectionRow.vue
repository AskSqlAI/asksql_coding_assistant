<template>
  <div class="conn-row">
    <div class="mark">{{ mark }}</div>
    <div class="body">
      <div class="name">{{ connection.source_id }}</div>
      <div class="meta">{{ meta }}</div>
      <div v-if="progress?.error" class="semantic failed">
        <span class="failed-text">{{ progress.error }}</span>
        <button type="button" class="retry" @click="emit('retry', connection)">{{ t('settings_retry') }}</button>
      </div>
      <div v-else-if="progress" class="scan">
        <span class="scan-text">{{ progress.text }}</span>
        <span class="scan-bar"><i :style="{ width: progress.percent + '%' }"></i></span>
      </div>
      <div v-else-if="semantic?.exists" class="semantic">{{ semanticText }}</div>
      <div v-else class="semantic missing">{{ t('settings_semantic_missing') }}</div>
    </div>
    <div class="acts">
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
import { computed } from 'vue'
import { NButton, NPopconfirm, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const props = defineProps({
  connection: { type: Object, required: true },
  progress: { type: Object, default: null }
})
const emit = defineEmits(['edit', 'changed', 'retry'])

const { t } = useI18n()
const message = useMessage()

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
.semantic.failed { display: flex; align-items: center; gap: 8px; color: #c0392b; }
.semantic.missing { color: #b45309; }
.failed-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.retry { border: 0; background: none; padding: 0; color: #4362e8; font-size: 11.5px; cursor: pointer; flex: 0 0 auto; }
.scan { display: flex; align-items: center; gap: 9px; padding-top: 5px; max-width: 560px; }
.scan-text { font-size: 11.5px; color: #666; white-space: nowrap; }
.scan-bar { flex: 1; height: 3px; border-radius: 2px; background: #eef0f5; overflow: hidden; }
.scan-bar i { display: block; height: 100%; background: #4362e8; transition: width .4s ease; }
.acts { display: flex; align-items: center; gap: 10px; flex: 0 0 auto; font-size: 12px; }
</style>
