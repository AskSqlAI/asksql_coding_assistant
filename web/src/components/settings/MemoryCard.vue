<template>
  <section class="card">
    <header class="card-head">
      <span class="title">{{ t('settings_memory') }}</span>
      <span class="spacer"></span>
      <NSelect :value="mode" :options="options" :loading="saving" :disabled="saving" style="width: 180px" @update:value="save" />
    </header>

    <template v-if="editable && files.length">
      <div class="chips">
        <button v-for="file in files" :key="file.source_id" type="button" class="chip"
          :class="{ on: file.source_id === sourceId }" @click="pick(file.source_id)">
          {{ file.source_id }}
        </button>
      </div>

      <div class="layout">
        <aside class="file-list">
          <button v-for="item in KINDS" :key="item" type="button" class="file-item"
            :class="{ on: item === kind }" @click="pickKind(item)">
            <span class="file-dot"></span>
            <span>{{ t(`settings_memory_${item}`) }}</span>
          </button>
        </aside>

        <MemoryFileEditor :key="`${sourceId}/${kind}`" :source-id="sourceId" :kind="kind"
          @dirty="dirty = $event" @saved="refresh" />
      </div>
    </template>
    <p v-else-if="!editable" class="locked">{{ t('settings_memory_edit_needs_active') }}</p>
    <div v-else-if="!loading" class="empty">{{ t('settings_connections_empty') }}</div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'
import MemoryFileEditor from '@/components/settings/MemoryFileEditor.vue'

const props = defineProps({ memory: { type: Object, default: null } })
const emit = defineEmits(['saved'])

const KINDS = ['preferences', 'memory']
const { t } = useI18n()
const message = useMessage()
const mode = ref('off')
const options = computed(() => [
  { value: 'off', label: t('settings_memory_off') },
  { value: 'on', label: t('settings_memory_active') }
])
const saving = ref(false)
const loading = ref(true)
const files = ref([])
const sourceId = ref('')
const kind = ref('preferences')
const dirty = ref(false)
// Hand-written files are a feature of automatic saving; with memory off nothing is read or
// written, so editing here would promise something the mode does not do.
const editable = computed(() => mode.value === 'on')

watch(() => props.memory, (value) => { mode.value = value?.enabled ? 'on' : 'off' }, { immediate: true })

const save = async (value) => {
  saving.value = true
  try {
    const result = await request.put('/sql_coder/settings', { memory: { enabled: value !== 'off' } })
    mode.value = result.memory?.enabled ? 'on' : 'off'
    emit('saved', result.memory)
  } catch (error) {
    mode.value = props.memory?.enabled ? 'on' : 'off'
    message.error(error.message)
  } finally { saving.value = false }
}

const refresh = async () => {
  try {
    files.value = await request.get('/sql_coder/memory/files')
    if (!files.value.some((file) => file.source_id === sourceId.value)) {
      sourceId.value = files.value[0]?.source_id || ''
    }
  } catch (error) {
    message.error(error.message)
  } finally { loading.value = false }
}

// Switching away from an edited file loses the draft, so ask before replacing the editor.
const leaving = () => !dirty.value || window.confirm(t('settings_memory_discard'))

const pick = (id) => {
  if (id === sourceId.value || !leaving()) return
  dirty.value = false
  sourceId.value = id
}

const pickKind = (next) => {
  if (next === kind.value || !leaving()) return
  dirty.value = false
  kind.value = next
}

onMounted(refresh)
</script>

<style scoped>
.card { background: #fff; border-radius: 16px; padding: 18px 20px 14px; margin-top: 14px; }
.card-head { display: flex; align-items: center; gap: 8px; }
.title { font-size: 14px; font-weight: 500; color: #333; }
.spacer { flex: 1; }
.locked { margin: 10px 2px 6px; font-size: 12.5px; color: #9aa3b2; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 12px 0 2px; }
.chip {
  font-family: inherit; font-size: 12px; padding: 3px 11px; border-radius: 12px; border: none;
  background: transparent; color: #6b7280; cursor: pointer; transition: background .15s, color .15s;
}
.chip:hover { background: #f7f8fb; color: #374151; }
.chip.on { background: #eceef3; color: #333; }
.layout { display: grid; grid-template-columns: 152px minmax(0, 1fr); gap: 0 24px; padding-top: 10px; }
.file-list { padding-top: 2px; }
.file-item {
  display: flex; align-items: center; gap: 6px; width: 100%; padding: 9px 8px; border: none;
  border-radius: 10px; background: transparent; font-family: inherit; font-size: 12.5px;
  color: #374151; cursor: pointer; text-align: left;
}
.file-item:hover { background: #f7f8fb; }
.file-item.on { background: #f0f3ff; font-weight: 500; color: #333; }
.file-dot { width: 5px; height: 5px; border-radius: 50%; background: #d9dfeb; flex: 0 0 auto; }
.file-item.on .file-dot { background: #4362e8; }
.empty { padding: 30px 0 20px; text-align: center; color: #a2aab8; font-size: 12.5px; }
</style>
