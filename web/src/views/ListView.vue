<template>
  <div class="coder-list-page">
    <header class="page-header">
      <div class="page-title">{{ t('home_title') }}</div>
      <div class="header-actions">
        <NInput v-model:value="keyword" clearable :placeholder="t('sql_coder_list_keyword')" class="search" />
        <LanguageSwitcher />
        <NButton size="small" type="primary" @click="createVisible = true">{{ t('sql_coder_list_create') }}</NButton>
      </div>
    </header>

    <div class="list-body">
      <div class="head-row">
        <span class="cell">{{ t('sql_coder_list_column_name') }}</span>
        <span class="cell">{{ t('coder_page_subject') }}</span>
        <span class="cell">{{ t('coder_page_dialect') }}</span>
        <span class="cell">{{ t('coder_list_version') }}</span>
        <span class="cell">{{ t('coder_list_updated') }}</span>
        <span class="cell">{{ t('sql_coder_actions') }}</span>
      </div>
      <div v-for="item in filtered" :key="item.id" class="row" role="button" tabindex="0"
        @click="open(item.id)" @keydown.enter="open(item.id)">
        <span class="cell name">{{ item.name }}</span>
        <span class="cell subject">{{ subjectOf(item) }}</span>
        <span class="cell dialect">{{ dialectLabel(item.dialect) }}</span>
        <span class="cell version">SQL v{{ item.sql_version }}</span>
        <span class="cell time">{{ formatTime(item.updated_at || item.created_at) }}</span>
        <span class="cell actions">
          <NPopconfirm @positive-click="remove(item)">
            <template #trigger>
              <button type="button" class="link danger" @click.stop>{{ t('sql_coder_delete') }}</button>
            </template>
            {{ t('sql_coder_list_delete_confirm') }}
          </NPopconfirm>
        </span>
      </div>
      <div v-if="loading" class="empty">{{ t('coder_page_loading') }}</div>
      <div v-else-if="!filtered.length" class="empty">{{ t('coder_page_empty') }}</div>
    </div>

    <CreateWorkspace v-model:show="createVisible" @created="onCreated" />
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NButton, NInput, NPopconfirm, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'
import CreateWorkspace from '@/components/CreateWorkspace.vue'
import LanguageSwitcher from '@/components/LanguageSwitcher.vue'

const { t } = useI18n()
const message = useMessage()
const router = useRouter()
const items = ref([])
const databases = ref([])
const keyword = ref('')
const loading = ref(true)
const createVisible = ref(false)

const filtered = computed(() => {
  const word = keyword.value.trim().toLowerCase()
  return items.value.filter((item) => !word || item.name.toLowerCase().includes(word))
})
const subjectOf = (item) => {
  const hit = databases.value.find((entry) => entry.source_id === item.source_id)
  return hit ? hit.label : item.source_id
}
const DIALECT_LABELS = { mysql: 'MySQL', postgresql: 'PostgreSQL', mssql: 'SQL Server', oracle: 'Oracle' }
const dialectLabel = (value) => DIALECT_LABELS[value] || value || '-'
const formatTime = (value) => String(value || '').replace('T', ' ').slice(0, 16)
const open = (id) => router.push({ name: 'workspace', params: { id } })
const remove = async (item) => {
  try {
    await request.del(`/sql_coder/workspaces/${item.id}`)
    items.value = items.value.filter((entry) => entry.id !== item.id)
    message.success(t('sql_coder_list_delete_success'))
  } catch (error) { message.error(error.message) }
}
const load = async () => {
  loading.value = true
  try {
    items.value = await request.get('/sql_coder/workspaces')
  } catch (error) {
    message.error(error.message)
  } finally { loading.value = false }
}
const onCreated = (item) => { createVisible.value = false; router.push({ name: 'workspace', params: { id: item.id } }) }

onMounted(async () => {
  databases.value = await request.get('/sql_coder/databases').catch(() => [])
  await load()
})
</script>

<style scoped>
.coder-list-page { display: flex; flex-direction: column; height: 100%; min-height: 0; background: #fff;
  border-radius: 14px; overflow: hidden; color: #242b3c; }
.page-header { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 14px 20px;
  border-bottom: 1px solid #edf0f5; }
.page-title { font-size: 17px; font-weight: 600; }
.header-actions { display: flex; align-items: center; gap: 8px; }
.search { width: 240px; }
.list-body { flex: 1; min-height: 0; overflow: auto; padding: 6px 20px 20px; }
.head-row { display: grid; grid-template-columns: 1fr 200px 110px 90px 150px 60px; align-items: center; gap: 12px;
  padding: 10px 12px; background: #f7f8fb; border-radius: 8px; font-size: 11.5px; color: #78849b; }
.row { display: grid; grid-template-columns: 1fr 200px 110px 90px 150px 60px; align-items: center; gap: 12px;
  width: 100%; padding: 11px 12px; border: 0; background: transparent; text-align: left; font: inherit;
  font-size: 12.5px; color: #242b3c; cursor: pointer; border-radius: 8px; }
.row:hover { background: #f7f9fd; }
.row:focus-visible { outline: 2px solid #bcd2f7; outline-offset: -2px; }
.cell { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cell.name { font-weight: 500; }
.cell.subject, .cell.time, .cell.version, .cell.dialect { color: #6b7688; font-size: 12px; }
.link { border: 0; background: transparent; font: inherit; font-size: 11.5px; cursor: pointer; padding: 0; }
.link.danger { color: #c74e39; }
.empty { padding: 46px 0; text-align: center; color: #a2aab8; font-size: 12.5px; }
</style>
