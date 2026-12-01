<template>
  <div class="structure-page">
    <header class="head">
      <h1 class="title">{{ t('ds_title') }}</h1>
      <span class="spacer"></span>
      <NSelect v-model:value="sourceId" :options="fileOptions" size="small" class="picker"
        :placeholder="t('ds_pick_file')" @update:value="loadStructure" />
      <NButton text type="primary" :loading="scanning" @click="regenerate">{{ t('settings_regenerate') }}</NButton>
    </header>

    <div class="body">
      <section class="panel list-panel">
        <div class="panel-head">
          <span class="panel-title">{{ t('ds_tables') }}</span>
          <span class="count">{{ tables.length }}</span>
        </div>
        <NInput v-model:value="keyword" size="small" :placeholder="t('ds_search_table')" class="search" />
        <div class="rows">
          <div v-for="table in filtered" :key="table.name" class="row"
            :class="{ on: table.name === selectedName }" @click="selectedName = table.name">
            <div class="row-main">
              <div class="row-name">{{ table.name }}</div>
              <div v-if="table.comment" class="row-comment">{{ table.comment }}</div>
            </div>
            <span class="row-count">{{ table.columns.length }} {{ t('ds_columns') }}</span>
          </div>
          <div v-if="loading" class="empty">{{ t('coder_page_loading') }}</div>
          <div v-else-if="!filtered.length" class="empty">{{ t('ds_no_table') }}</div>
        </div>
      </section>

      <section class="panel detail">
        <template v-if="selected">
          <h2 class="detail-title">{{ selected.name }}</h2>
          <div class="detail-meta">{{ selected.columns.length }} {{ t('ds_columns') }}</div>
          <table class="cols">
            <thead>
              <tr>
                <th>{{ t('ds_column') }}</th><th>{{ t('ds_type') }}</th>
                <th v-if="showMeaning">{{ t('ds_meaning') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="column in selected.columns" :key="column.name">
                <td class="col-name">{{ column.name }}</td>
                <td class="col-type">{{ column.type }}</td>
                <td v-if="showMeaning">{{ column.description }}</td>
              </tr>
            </tbody>
          </table>
        </template>
        <div v-else class="empty">{{ t('ds_no_table_selected') }}</div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { NButton, NInput, NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request, streamRequest } from '@/api.js'

const { t } = useI18n()
const message = useMessage()
const files = ref([])
const sourceId = ref('')
const tables = ref([])
const keyword = ref('')
const selectedName = ref('')
const loading = ref(false)
const scanning = ref(false)

const fileOptions = computed(() => files.value.map((item) => ({
  label: `${item.source_id} · ${item.tables} ${t('unit_tables')}`, value: item.source_id
})))
// A whole column of empty cells is noise: the YAML only carries meanings when someone wrote them.
const showMeaning = computed(() => Boolean(selected.value?.columns.some((column) => column.description)))
const filtered = computed(() => {
  const word = keyword.value.trim().toLowerCase()
  return tables.value.filter((table) => !word || table.name.toLowerCase().includes(word))
})
const selected = computed(() => tables.value.find((table) => table.name === selectedName.value) || null)

const loadFiles = async () => {
  files.value = await request.get('/sql_coder/semantic')
  const wanted = new URLSearchParams(window.location.search).get('source')
  sourceId.value = (wanted && files.value.some((item) => item.source_id === wanted))
    ? wanted
    : (files.value[0]?.source_id || '')
}

const loadStructure = async () => {
  if (!sourceId.value) { tables.value = []; return }
  loading.value = true
  try {
    const result = await request.get(`/sql_coder/semantic/${encodeURIComponent(sourceId.value)}/structure`)
    tables.value = result.tables || []
    selectedName.value = tables.value[0]?.name || ''
  } catch (error) {
    message.error(error.message)
    tables.value = []
  } finally { loading.value = false }
}

const regenerate = async () => {
  if (!sourceId.value) return
  scanning.value = true
  try {
    await streamRequest(`/sql_coder/semantic/${encodeURIComponent(sourceId.value)}/scan`, {}, (event) => {
      if (event.type === 'scan.error') message.error(event.message || event.error_code)
    })
    await loadFiles()
    await loadStructure()
  } catch (error) {
    message.error(error.message)
  } finally { scanning.value = false }
}

onMounted(async () => {
  try { await loadFiles() } catch (error) { message.error(error.message) }
  await loadStructure()
})
</script>

<style scoped>
.structure-page {
  height: 100%; padding: 12px; box-sizing: border-box; display: flex; flex-direction: column;
  background: #f3f5fb;
}
.head { display: flex; align-items: center; gap: 12px; padding: 2px 4px 12px; }
.title { margin: 0; font-size: 17px; font-weight: 500; color: #333; }
.spacer { flex: 1; }
.picker { width: 280px; }
.body { flex: 1; min-height: 0; display: grid; grid-template-columns: 320px 1fr; gap: 12px; }
.panel { background: #fff; border-radius: 12px; padding: 12px 14px; min-height: 0; display: flex; flex-direction: column; }
.panel-head { display: flex; align-items: center; gap: 8px; padding-bottom: 10px; }
.panel-title { font-size: 12.5px; font-weight: 500; color: #333; }
.count { font-size: 11px; color: #666; background: #f7f8fb; border-radius: 9px; padding: 1px 7px; }
.search { margin-bottom: 8px; }
.rows { flex: 1; min-height: 0; overflow: auto; }
.row { display: flex; align-items: center; gap: 9px; padding: 9px 8px; border-radius: 10px; cursor: pointer; }
.row:hover { background: #f7f8fb; }
.row.on { background: #f0f3ff; }
.row-main { min-width: 0; }
.row-name { font-size: 12.5px; color: #374151; }
.row-comment { font-size: 11px; color: #666; padding-top: 2px; }
.row-count { margin-left: auto; font-size: 11px; color: #9aa3b2; white-space: nowrap; }
.detail { overflow: auto; }
.detail-title { margin: 0; font-size: 16px; font-weight: 500; color: #333; }
.detail-meta { font-size: 11.5px; color: #666; padding: 4px 0 12px; }
.cols { width: 100%; border-collapse: collapse; font-size: 12px; }
.cols th { text-align: left; font-weight: 400; color: #666; font-size: 11px; padding: 6px 8px; border-bottom: 1px solid #eceef3; }
.cols td { padding: 8px; border-bottom: 1px solid #eceef3; color: #374151; }
.cols td.col-type { color: #666; font-size: 11.5px; }
.empty { padding: 40px 0; text-align: center; color: #a2aab8; font-size: 12.5px; }
</style>
