<template>
  <div class="structure-page">
    <header class="head">
      <h1 class="title">{{ t('ds_title') }}</h1>
      <span class="spacer"></span>
      <NSelect v-if="files.length" v-model:value="sourceId" :options="fileOptions" size="small"
        class="picker" :placeholder="t('ds_pick_file')" @update:value="loadStructure" />
    </header>

    <div v-if="!filesLoading && !files.length" class="empty-state">
      <div class="es-title">{{ t('ds_empty_title') }}</div>
      <p class="es-hint">{{ t('ds_empty_hint') }}</p>
      <NButton text type="primary" @click="openSettings">{{ t('ds_empty_action') }}</NButton>
    </div>

    <div v-else ref="bodyRef" class="body">
      <section class="panel list-panel" :style="{ width: listWidth + 'px' }">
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

      <div class="splitter splitter-v" :class="{ on: dragging === 'x' }"
        @mousedown="startResize('x', $event)"></div>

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

          <div class="splitter splitter-h" :class="{ on: dragging === 'y' }"
            @mousedown="startResize('y', $event)"></div>

          <div class="data-block" :style="dataStyle">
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
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { NInput, NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const { t } = useI18n()
const message = useMessage()
const files = ref([])
const filesLoading = ref(true)
const sourceId = ref('')
const tables = ref([])
const keyword = ref('')
const selectedName = ref('')
const loading = ref(false)
const bodyRef = ref(null)
// Panels hold the size the user dragged them to; nothing here is decided by a fixed proportion.
const listWidth = ref(Number(localStorage.getItem('coder_structure_list_width')) || 320)
const dataHeight = ref(Number(localStorage.getItem('coder_structure_data_height')) || 0)
const dragging = ref('')
const dataStyle = computed(() => (dataHeight.value > 0
  ? { height: `${dataHeight.value}px`, maxHeight: 'none' }
  : {}))
let drag = null
const rows = ref([])
const rowColumns = ref([])
const rowsLoading = ref(false)
const rowsError = ref('')
// Tables already opened are not fetched again: the preview is a static slice of one semantic file, so switching back must not reconnect.
const rowsCache = new Map()

const clampSizes = () => {
  const body = bodyRef.value
  if (!body) return
  const limit = Math.max(220, Math.round(body.clientWidth * 0.45))
  if (listWidth.value > body.clientWidth - 380) listWidth.value = limit
  const detail = body.querySelector('.detail')
  if (dataHeight.value && detail && dataHeight.value > detail.clientHeight - 200) {
    // The window got shorter; keep enough room for the column list instead of pinning the
    // preview over it.
    dataHeight.value = 0
  }
}

const startResize = (axis, event) => {
  event.preventDefault()
  const handle = event.currentTarget
  const target = axis === 'x' ? handle.previousElementSibling : handle.nextElementSibling
  const container = axis === 'x' ? bodyRef.value : target.parentElement
  drag = {
    axis,
    start: axis === 'x' ? event.clientX : event.clientY,
    // The reference is the number the style actually carries: offsetWidth would include the
    // panel padding and the first drag would jump by that much.
    base: axis === 'x' ? listWidth.value : (dataHeight.value || target.offsetHeight),
    min: axis === 'x' ? 220 : 110,
    max: axis === 'x' ? container.clientWidth - 380 : container.clientHeight - 220,
  }
  dragging.value = axis
  document.body.style.cursor = axis === 'x' ? 'col-resize' : 'row-resize'
  document.body.style.userSelect = 'none'
  window.addEventListener('mousemove', onResize)
  window.addEventListener('mouseup', stopResize)
}

const onResize = (event) => {
  if (!drag) return
  const delta = (drag.axis === 'x' ? event.clientX : event.clientY) - drag.start
  // The horizontal handle sits above the preview: dragging down must shrink it.
  const wanted = drag.axis === 'x' ? drag.base + delta : drag.base - delta
  const value = Math.round(Math.min(drag.max, Math.max(drag.min, wanted)))
  if (drag.axis === 'x') listWidth.value = value
  else dataHeight.value = value
}

const stopResize = () => {
  if (!drag) return
  const axis = drag.axis
  drag = null
  dragging.value = ''
  document.body.style.cursor = ''
  document.body.style.userSelect = ''
  window.removeEventListener('mousemove', onResize)
  window.removeEventListener('mouseup', stopResize)
  localStorage.setItem(axis === 'x' ? 'coder_structure_list_width' : 'coder_structure_data_height',
    String(axis === 'x' ? listWidth.value : dataHeight.value))
}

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

const openSettings = () => {
  // The structure window is standalone; settings live in the main shell, so open a tab for it.
  window.open('/settings', '_blank', 'noopener')
}

const loadFiles = async () => {
  filesLoading.value = true
  try {
    files.value = await request.get('/sql_coder/semantic')
  } finally { filesLoading.value = false }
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
  clampSizes()
  window.addEventListener('resize', clampSizes)
  try { await loadFiles() } catch (error) { message.error(error.message) }
  await loadStructure()
})

onUnmounted(() => {
  window.removeEventListener('resize', clampSizes)
  stopResize()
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
.body { flex: 1; min-height: 0; display: flex; }
.empty-state {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 6px; padding: 0 40px; background: #fff; border-radius: 14px; text-align: center;
}
.es-title { font-size: 14px; font-weight: 500; color: #333; }
.es-hint { margin: 0 0 4px; max-width: 520px; font-size: 12.5px; line-height: 1.7; color: #6b7280; }
.list-panel { flex: 0 0 auto; }
/* A thin line inside a wider hit area: the border reads as 1px, but grabbing it does not need
   pixel precision. */
.splitter { flex: 0 0 auto; position: relative; }
.splitter::after {
  content: ''; position: absolute; background: #d9dfeb; transition: background .15s;
}
.splitter:hover::after { background: #c9d1e2; }
.splitter.on::after { background: #4362e8; }
.splitter-v { width: 9px; cursor: col-resize; }
.splitter-v::after { top: 4px; bottom: 4px; left: 4px; width: 1px; }
.splitter-h { height: 9px; cursor: row-resize; }
.splitter-h::after { left: 0; right: 0; top: 4px; height: 1px; }

/* Scrolling still works; the bar is what makes a dense list look noisy. */
.rows, .cols-wrap, .data-body, .table-wrap { scrollbar-width: none; -ms-overflow-style: none; }
.rows::-webkit-scrollbar, .cols-wrap::-webkit-scrollbar,
.data-body::-webkit-scrollbar, .table-wrap::-webkit-scrollbar { width: 0; height: 0; display: none; }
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
.detail { flex: 1; min-width: 0; overflow: hidden; }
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
