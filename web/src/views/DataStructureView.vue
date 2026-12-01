<template>
  <div class="structure-page">
    <header class="head">
      <h1 class="title">{{ t('ds_title') }}</h1>
      <span class="spacer"></span>
      <NSelect v-model:value="sourceId" :options="fileOptions" size="small" class="picker"
        :placeholder="t('ds_pick_file')" @update:value="loadStructure" />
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
          <div class="cols-wrap">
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
          </div>

          <div class="data-block">
            <div class="data-head">
              <span class="data-title">{{ t('ds_data_preview') }}</span>
              <span class="data-count">{{ rows.length }}</span>
            </div>
            <div class="data-body">
              <div v-if="rowsLoading" class="empty">{{ t('ds_rows_loading') }}</div>
              <div v-else-if="rowsError" class="empty">{{ rowsError }}</div>
              <div v-else-if="!rows.length" class="empty">{{ t('ds_rows_empty') }}</div>
              <div v-else class="table-wrap">
                <table class="data-rows">
                  <thead>
                    <tr><th v-for="column in rowColumns" :key="column">{{ column }}</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, index) in rows" :key="index">
                      <td v-for="column in rowColumns" :key="column">{{ display(row[column]) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </template>
        <div v-else class="empty">{{ t('ds_no_table_selected') }}</div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { NInput, NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const { t } = useI18n()
const message = useMessage()
const files = ref([])
const sourceId = ref('')
const tables = ref([])
const keyword = ref('')
const selectedName = ref('')
const loading = ref(false)
const rows = ref([])
const rowColumns = ref([])
const rowsLoading = ref(false)
const rowsError = ref('')
// 看过的表不再请求：预览是同一份语义文件下的静态切片，来回切不该反复连库。
const rowsCache = new Map()

const display = (value) => {
  if (value === null || value === undefined) return '—'
  const text = String(value)
  return text.length > 80 ? text.slice(0, 80) + '…' : text
}

const loadRows = async () => {
  rows.value = []
  rowColumns.value = []
  rowsError.value = ''
  if (!selected.value) return
  const key = `${sourceId.value}::${selected.value.name}`
  if (rowsCache.has(key)) {
    const cached = rowsCache.get(key)
    rowColumns.value = cached.columns || []
    rows.value = cached.rows || []
    return
  }
  rowsLoading.value = true
  try {
    const result = await request.get(
      `/sql_coder/semantic/${encodeURIComponent(sourceId.value)}/rows`
      + `?table=${encodeURIComponent(selected.value.name)}&limit=10`)
    rowColumns.value = result.columns || []
    rows.value = result.rows || []
    rowsCache.set(key, { columns: rowColumns.value, rows: rows.value })
  } catch (error) {
    rowsError.value = error.message
  } finally { rowsLoading.value = false }
}

watch(selectedName, loadRows)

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
  // A file without a configured connection can still show its fields, but not its rows, so prefer
  // one that is connected when the window opens without an explicit source.
  const fallback = files.value.find((item) => item.connected) || files.value[0]
  sourceId.value = (wanted && files.value.some((item) => item.source_id === wanted))
    ? wanted
    : (fallback?.source_id || '')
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
.detail { overflow: hidden; }
.detail-title { margin: 0; font-size: 16px; font-weight: 500; color: #333; }
.detail-meta { font-size: 11.5px; color: #666; padding: 4px 0 12px; }
/* The column list takes the leftover height and scrolls on its own, so the sample rows keep a
   fixed place at the bottom instead of being pushed out of the window by a wide table. */
.cols-wrap { flex: 1; min-height: 0; overflow: auto; }
.cols { width: 100%; border-collapse: collapse; font-size: 12px; }
.cols th { text-align: left; font-weight: 400; color: #666; font-size: 11px; padding: 6px 8px;
  border-bottom: 1px solid #eceef3; position: sticky; top: 0; background: #fff; z-index: 1; }
.cols td { padding: 8px; border-bottom: 1px solid #eceef3; color: #374151; }
.cols td.col-type { color: #666; font-size: 11.5px; }
.data-block { flex: 0 0 auto; display: flex; flex-direction: column; min-height: 0; max-height: 52%; }
.data-head { display: flex; align-items: center; gap: 8px; padding: 14px 0 8px; flex: 0 0 auto; }
.data-body { min-height: 0; overflow: auto; }
.data-title { font-size: 12.5px; font-weight: 500; color: #333; }
.data-count { font-size: 11px; color: #666; background: #f7f8fb; border-radius: 9px; padding: 1px 7px; }
.table-wrap { overflow: auto; padding-bottom: 4px; }
.data-rows { width: 100%; border-collapse: collapse; font-size: 11.5px; white-space: nowrap; }
.data-rows th { text-align: left; font-weight: 400; color: #666; font-size: 10.5px; padding: 5px 8px;
  border-bottom: 1px solid #eceef3; background: #fafbfd; position: sticky; top: 0; }
.data-rows td { padding: 6px 8px; border-bottom: 1px solid #f2f4f8; color: #374151; max-width: 260px;
  overflow: hidden; text-overflow: ellipsis; }
.empty { padding: 40px 0; text-align: center; color: #a2aab8; font-size: 12.5px; }
</style>
