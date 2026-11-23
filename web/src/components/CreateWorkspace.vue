<template>
  <NModal :show="show" preset="card" :title="t('sql_coder_list_create')" class="coder-create-modal"
    :style="{ width: 'min(560px, 92vw)' }" :mask-closable="false" :bordered="false"
    @update:show="(value) => emit('update:show', value)">
    <div class="create-form">
      <label>
        <span>{{ t('coder_page_name') }}</span>
        <NInput v-model:value="form.name" :placeholder="t('coder_page_name_placeholder')" maxlength="256" />
      </label>
      <label>
        <span>{{ t('coder_page_subject') }}</span>
        <NSelect v-model:value="form.source_id" :options="databaseOptions" filterable
          @update:value="syncDialect" />
      </label>
      <label>
        <span>{{ t('coder_page_dialect') }}</span>
        <NSelect v-model:value="form.dialect" :options="dialectOptions" disabled />
      </label>
    </div>
    <template #footer>
      <div class="modal-footer">
        <NButton @click="emit('update:show', false)">{{ t('sql_coder_cancel') }}</NButton>
        <NButton type="primary" :loading="creating" :disabled="!form.name.trim() || !form.source_id" @click="create">
          {{ t('coder_page_create') }}
        </NButton>
      </div>
    </template>
  </NModal>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { NButton, NInput, NModal, NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const props = defineProps({
  show: { type: Boolean, default: false },
  sourceId: { type: String, default: '' },
  beforeCreate: { type: Function, default: null }
})
const emit = defineEmits(['update:show', 'created'])

const { t, locale } = useI18n()
const message = useMessage()
const databases = ref([])
const creating = ref(false)
const form = reactive({ name: '', source_id: props.sourceId || '', dialect: 'mysql' })

const databaseOptions = computed(() => databases.value
  .filter((item) => item.has_semantic)
  .map((item) => ({ label: item.label, value: item.source_id })))
const DIALECT_LABELS = { mysql: 'MySQL', postgresql: 'PostgreSQL', mssql: 'SQL Server', oracle: 'Oracle' }
const dialectOptions = computed(() => [{ label: DIALECT_LABELS[form.dialect] || form.dialect, value: form.dialect }])

const syncDialect = (value) => {
  const hit = databases.value.find((item) => item.source_id === value)
  if (hit) form.dialect = hit.dialect
}

const create = async () => {
  if (!form.name.trim() || !form.source_id) return
  creating.value = true
  try {
    if (props.beforeCreate && !(await props.beforeCreate())) return
    const detail = await request.post('/sql_coder/workspaces', {
      name: form.name.trim(), source_id: form.source_id,
      language: locale.value === 'zh-CN' ? 'chinese' : 'english'
    })
    message.success(t('sql_coder_create_success'))
    emit('update:show', false)
    emit('created', detail)
    form.name = ''
  } catch (error) {
    message.error(error.message)
  } finally {
    creating.value = false
  }
}

watch(() => props.show, (visible) => {
  if (!visible) return
  form.name = ''
  if (props.sourceId && databases.value.some((item) => item.source_id === props.sourceId)) {
    form.source_id = props.sourceId
    syncDialect(form.source_id)
  }
})
onMounted(async () => {
  databases.value = await request.get('/sql_coder/databases')
  if (!form.source_id) form.source_id = databases.value.find((item) => item.has_semantic)?.source_id || ''
  syncDialect(form.source_id)
})
</script>

<style scoped>
.create-form { display: flex; flex-direction: column; gap: 14px; }
.create-form label { display: flex; flex-direction: column; gap: 7px; }
.create-form label span { font-size: 12px; color: #78849b; }
.modal-footer { display: flex; justify-content: flex-end; gap: 8px; }
</style>
