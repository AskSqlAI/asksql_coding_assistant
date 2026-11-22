<template>
  <div class="sql-debug-result-panel">
    <div v-if="busy" class="loading">
      <span class="spin" />
      <span>{{ $t('sql_debug_running') }}</span>
    </div>

    <template v-else>
      <div class="panel-tabs">
        <button v-for="tab in panelTabs" :key="tab.key" type="button" class="panel-tab"
          :class="{ active: activeTab === tab.key }" @click="activeTab = tab.key">{{ tab.label }}</button>
      </div>

      <div v-if="results.length > 1" class="result-switches">
        <button v-for="(item, index) in results" :key="`${item.target || 'result'}-${index}`" type="button"
          class="result-switch" :class="{ active: activeResultIndex === index }" @click="activeResultIndex = index">
          {{ item.target || `${$t('sql_debug_results_tab')} ${index + 1}` }}
        </button>
      </div>

      <div class="panel-body">
        <template v-if="activeTab === 'output'">
          <div v-if="curResult && !failedError && curResult.columns?.length" class="output-view">
            <div class="table-wrap">
              <table class="sql-debug-table">
                <thead>
                  <tr><th v-for="col in curResult.columns" :key="col">{{ col }}</th></tr>
                </thead>
                <tbody>
                  <tr v-for="(row, rowIndex) in curResult.rows" :key="rowIndex">
                    <td v-for="col in curResult.columns" :key="col">{{ row[col] }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <div v-else-if="failedError" class="error-view">
            <pre class="error-text">{{ failedError }}</pre>
          </div>
          <div v-else class="empty-view">{{ $t('sql_debug_no_output') }}</div>
        </template>
        <template v-else>
          <div class="console-view">
            <div class="console-block">
              <pre v-if="formattedDebugSql" class="console-text">{{ formattedDebugSql }}</pre>
              <div v-else class="empty-view">{{ $t('sql_debug_no_console') }}</div>
            </div>
          </div>
        </template>
      </div>

    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { format } from 'sql-formatter'

const { t } = useI18n()
const props = defineProps({
  sql: { type: String, default: '' },
  result: { type: Object, default: null },
  error: { type: String, default: '' },
  loading: Boolean
})

const busy = computed(() => props.loading)
const activeTab = ref('output')
const activeResultIndex = ref(0)
const panelTabs = computed(() => [
  { key: 'output', label: t('sql_debug_results_tab') },
  { key: 'console', label: t('sql_debug_panel_debug_sql') }
])
const results = computed(() => props.result?.results || [])
const curResult = computed(() => results.value[activeResultIndex.value] || results.value[0] || null)
const failedError = computed(() => props.error || curResult.value?.error || '')
const formattedDebugSql = computed(() => {
  const raw = curResult.value?.debug_sql || curResult.value?.sql ||
    (props.result?.targets?.length === 1 ? props.result.targets[0].sql : '') || props.sql || ''
  if (!raw) return ''
  try { return format(raw, { language: 'mysql' }) } catch { return raw }
})

defineExpose({})
</script>

<style scoped>
.sql-debug-result-panel { display: flex; flex-direction: column; min-height: 0; height: 100%;
  background: #f8faff; color: #1f2430; }
.loading { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; gap: 10px;
  color: rgba(31, 35, 53, .62); font-size: 13px; }
.spin { width: 16px; height: 16px; border: 2px solid rgba(69, 96, 255, .25); border-top-color: #4560ff;
  border-radius: 50%; animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.panel-tabs { display: flex; align-items: center; gap: 4px; padding: 8px 12px 0; }
.panel-tab { border: 0; background: transparent; color: #78849b; font: inherit; font-size: 11.5px;
  padding: 4px 9px; border-radius: 6px; cursor: pointer; }
.panel-tab.active { background: #fff; color: #0d4ea8; font-weight: 500; box-shadow: 0 1px 2px rgba(24, 43, 90, .08); }
.result-switches { display: flex; gap: 6px; flex-wrap: wrap; padding: 8px 12px 0; }
.result-switch { border: 1px solid #dce5f5; background: #fff; color: #5c6678; border-radius: 6px;
  font: inherit; font-size: 11px; padding: 3px 8px; cursor: pointer; }
.result-switch.active { border-color: #bcd2f7; background: #eef4ff; color: #0d4ea8; }
.panel-body { flex: 1; min-height: 0; overflow: auto; padding: 8px 12px 10px; }
.table-wrap { background: #fff; border-radius: 8px; overflow: auto; }
.sql-debug-table { border-collapse: collapse; width: 100%; font-size: 11.5px; }
.sql-debug-table th { position: sticky; top: 0; background: #f4f7fd; color: #40506b; font-weight: 600;
  text-align: left; padding: 7px 10px; white-space: nowrap; }
.sql-debug-table td { padding: 6px 10px; border-top: 1px solid #eef1f7; color: #333c4e; white-space: nowrap;
  font-family: "Roboto Mono", monospace; }
.error-view { padding: 4px; }
.error-text { margin: 0; padding: 12px 14px; background: #fff4f4; color: #b3403a; border-radius: 8px;
  font-size: 12px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.empty-view { display: flex; align-items: center; justify-content: center; height: 100%; min-height: 90px;
  color: #a2aab8; font-size: 12px; }
.console-view { height: 100%; }
.console-block { background: #fff; border-radius: 8px; padding: 4px; }
.console-text { margin: 0; padding: 10px 12px; font-size: 11.5px; line-height: 1.7; color: #1f2335;
  white-space: pre-wrap; overflow-wrap: anywhere; font-family: "Roboto Mono", monospace; }
</style>
