<template>
  <div class="settings-page">
    <h1 class="page-title">{{ t('settings_title') }}</h1>

    <ModelCard :llm="llm" @saved="(value) => (llm = value)" />

    <section class="card">
      <header class="card-head">
        <span class="title">{{ t('settings_connections') }}</span>
        <span class="count">{{ connections.length }}</span>
        <span class="spacer"></span>
        <NButton text type="primary" @click="openCreate">{{ t('settings_add_connection') }}</NButton>
      </header>
      <div v-if="loading" class="empty">{{ t('coder_page_loading') }}</div>
      <div v-else-if="!connections.length" class="empty">{{ t('settings_connections_empty') }}</div>
      <div v-else class="list">
        <ConnectionRow v-for="item in connections" :key="item.source_id" :connection="item"
          @edit="openEdit" @changed="loadConnections" />
      </div>
    </section>

    <MemoryCard :memory="memory" @saved="(value) => (memory = value)" />

    <ConnectionDialog v-model:show="dialogVisible" :connection="editing"
      @saved="() => loadConnections()" />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { NButton, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'
import ModelCard from '@/components/settings/ModelCard.vue'
import MemoryCard from '@/components/settings/MemoryCard.vue'
import ConnectionRow from '@/components/settings/ConnectionRow.vue'
import ConnectionDialog from '@/components/settings/ConnectionDialog.vue'

const { t } = useI18n()
const message = useMessage()
const llm = ref(null)
const memory = ref(null)
const connections = ref([])
const loading = ref(true)
const dialogVisible = ref(false)
const editing = ref(null)

const loadSettings = async () => {
  try {
    const result = await request.get('/sql_coder/settings')
    llm.value = result.llm
    memory.value = result.memory || { enabled: false }
  } catch (error) { message.error(error.message) }
}

const loadConnections = async () => {
  loading.value = true
  try {
    connections.value = await request.get('/sql_coder/connections')
  } catch (error) {
    message.error(error.message)
  } finally { loading.value = false }
}

const openCreate = () => { editing.value = null; dialogVisible.value = true }
const openEdit = (item) => { editing.value = item; dialogVisible.value = true }

onMounted(async () => {
  await Promise.all([loadSettings(), loadConnections()])
})
</script>

<style scoped>
.settings-page { height: 100%; overflow: auto; padding: 18px 20px 28px; box-sizing: border-box; }
.page-title { margin: 0 0 14px; font-size: 20px; font-weight: 500; color: #333; }
.card { background: #fff; border-radius: 16px; padding: 18px 20px 8px; margin-top: 14px; }
.card-head { display: flex; align-items: center; gap: 8px; padding-bottom: 6px; }
.title { font-size: 14px; font-weight: 500; color: #333; }
.count { font-size: 11px; color: #666; background: #f7f8fb; border-radius: 10px; padding: 1px 7px; }
.spacer { flex: 1; }
.list { padding: 2px 0 4px; }
.list :deep(.conn-row + .conn-row) { border-top: 1px solid #eceef3; }
.empty { padding: 40px 0; text-align: center; color: #a2aab8; font-size: 12.5px; }
</style>
