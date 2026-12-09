<template>
  <div class="file-editor">
    <header class="editor-head">
      <span class="editor-title">{{ t(`settings_memory_${kind}`) }}</span>
      <span class="editor-file">{{ path }}</span>
    </header>

    <div class="help" :class="{ collapsed }">
      <button class="help-toggle" type="button" @click="collapsed = !collapsed">
        {{ collapsed ? t('settings_memory_help_show') : t('settings_memory_help_hide') }}
      </button>
      <p>{{ t(`settings_memory_${kind}_help`) }}</p>
      <p v-if="!collapsed">{{ t(`settings_memory_${kind}_help_more`) }}</p>
    </div>

    <NInput v-model:value="text" type="textarea" class="code" :class="{ invalid: hasErrors }"
      :autosize="{ minRows: 14, maxRows: 30 }" spellcheck="false" @blur="check" />

    <div v-if="hasErrors" class="errors">
      <div class="errors-head">{{ t('settings_memory_errors', { count: errors.length }) }}</div>
      <div v-for="issue in shown" :key="`${issue.line}-${issue.message}`" class="error-row"
        @click="focusLine(issue.line)">
        <span class="error-line">{{ t('settings_memory_line', { line: issue.line }) }}</span>
        <span>{{ issue.message }}</span>
      </div>
      <div v-if="errors.length > LIMIT" class="error-more" @click="expanded = !expanded">
        {{ expanded ? t('settings_memory_collapse') : t('settings_memory_more', { count: errors.length - LIMIT }) }}
      </div>
    </div>

    <div class="status">
      <span v-if="dirty" class="status-text">{{ t('settings_memory_dirty') }}</span>
      <div class="actions">
        <NButton text type="primary" :disabled="!dirty || loading" :loading="saving" @click="save">
          {{ t('settings_memory_save') }}
        </NButton>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { NButton, NInput, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const props = defineProps({
  sourceId: { type: String, required: true },
  kind: { type: String, required: true }        // 'preferences' | 'memory'
})
const emit = defineEmits(['saved', 'dirty'])

const LIMIT = 3
const { t } = useI18n()
const message = useMessage()

const text = ref('')
const saved = ref('')
const version = ref('')
const fileFormat = ref({ heading_separator: '｜', heading_labels: [], field_prefixes: {}, field_labels: {}, empty_definitions: [] })
const errors = ref([])
const validated = ref(false)
const expanded = ref(false)
const collapsed = ref(false)
const loading = ref(true)
const saving = ref(false)

const dirty = computed(() => text.value !== saved.value)
const hasErrors = computed(() => validated.value && errors.value.length > 0)
const shown = computed(() => (expanded.value ? errors.value : errors.value.slice(0, LIMIT)))
const path = computed(() => `memory/${props.sourceId}/${props.kind === 'preferences' ? 'preferences' : 'memory'}.md`)

const apply = (result) => {
  text.value = result.text
  saved.value = result.text
  version.value = result.version
  fileFormat.value = result.format
  // A freshly read file is not proof the person's edits are fine, but re-reporting the problems
  // it already had would greet every visit with red text. Errors appear on blur or on save.
  errors.value = result.issues || []
  validated.value = false
  expanded.value = false
}

const load = async () => {
  loading.value = true
  try {
    apply(await request.get(`/sql_coder/memory/files/${props.sourceId}/${props.kind}`))
    emit('dirty', false)
  } catch (error) {
    message.error(error.message)
  } finally { loading.value = false }
}

const check = () => {
  if (!dirty.value) return
  validated.value = true
  errors.value = errorsFrom(text.value)
}

// Local check runs only to answer "can this be saved". The same rules exist on the server and
// it re-checks on save, so a disagreement can never store a file the renderer cannot read back.
const errorsFrom = (value) => {
  const out = []
  const lines = value.split('\n')
  if (props.kind === 'preferences') {
    const seen = new Map()
    lines.forEach((raw, index) => {
      const line = raw.trim()
      if (!line || line.startsWith('#')) return
      if (!line.startsWith('- ')) {
        out.push({ line: index + 1, message: t('settings_memory_err_prefix') })
        return
      }
      const body = line.slice(2).trim()
      if (!body) out.push({ line: index + 1, message: t('settings_memory_err_empty') })
      else if (body.length > 300) out.push({ line: index + 1, message: t('settings_memory_err_long', { limit: 300, length: body.length }) })
      else if (seen.has(body)) out.push({ line: index + 1, message: t('settings_memory_err_dup', { line: seen.get(body) }) })
      else seen.set(body, index + 1)
    })
    return out
  }
  const names = new Map()
  let section = null
  let fields = []
  const close = () => {
    if (section && !fields.includes('definition')) {
      out.push({ line: section.line, message: t('settings_memory_err_no_def', { name: section.name }) })
    }
  }
  lines.forEach((raw, index) => {
    const line = raw.trim()
    if (!line || (line.startsWith('#') && !line.startsWith('## ')) || fileFormat.value.empty_definitions.includes(line)) return
    if (line.startsWith('## ')) {
      close()
      const parts = line.slice(3).split(fileFormat.value.heading_separator).map((part) => part.trim())
      if (parts.length !== 2 || parts.some((part) => !part)) {
        out.push({ line: index + 1, message: t('settings_memory_err_heading') })
        section = null
        fields = []
        return
      }
      if (!fileFormat.value.heading_labels.includes(parts[0])) out.push({ line: index + 1, message: t('settings_memory_err_type') })
      if (names.has(parts[1])) out.push({ line: index + 1, message: t('settings_memory_err_name', { name: parts[1], line: names.get(parts[1]) }) })
      else names.set(parts[1], index + 1)
      section = { name: parts[1], line: index + 1 }
      fields = []
      return
    }
    if (!section) {
      out.push({ line: index + 1, message: t('settings_memory_err_outside') })
      return
    }
    const match = Object.entries(fileFormat.value.field_prefixes).flatMap(([name, prefixes]) =>
      prefixes.map((prefix) => ({ name, prefix }))).find(({ prefix }) => line.startsWith(prefix))
    const field = match?.name
    const label = fileFormat.value.field_labels[field]
    if (!field) out.push({ line: index + 1, message: t('settings_memory_err_field') })
    else if (fields.includes(field)) out.push({ line: index + 1, message: t('settings_memory_err_twice', { field: label }) })
    else if (!line.slice(match.prefix.length).trim()) out.push({ line: index + 1, message: t('settings_memory_err_blank', { field: label }) })
    else fields.push(field)
  })
  close()
  return out.sort((a, b) => a.line - b.line).map((issue, i) => ({ ...issue, message: issue.message }))
}

watch(() => text.value, () => {
  emit('dirty', dirty.value)
  // Once a problem has been shown, follow the typing so the fix clears it immediately.
  if (validated.value) errors.value = errorsFrom(text.value)
})

const focusLine = (number) => {
  const node = document.querySelector(`.file-editor textarea`)
  if (!node) return
  const lines = text.value.split('\n')
  const start = lines.slice(0, number - 1).reduce((sum, line) => sum + line.length + 1, 0)
  node.focus()
  node.setSelectionRange(start, start + (lines[number - 1] || '').length)
}

const save = async () => {
  check()
  if (errors.value.length) {
    message.warning(t('settings_memory_err_save'))
    return
  }
  saving.value = true
  try {
    apply(await request.put(`/sql_coder/memory/files/${props.sourceId}/${props.kind}`,
      { text: text.value, version: version.value }))
    emit('saved')
    message.success(t('settings_saved'))
  } catch (error) {
    if (error.code === 'MEMORY_FILE_STALE') {
      message.warning(t('settings_memory_stale'))
      await load()
    } else {
      message.error(error.message)
    }
  } finally { saving.value = false }
}

onMounted(load)
</script>

<style scoped>
.editor-head { display: flex; align-items: baseline; gap: 8px; }
.editor-title { font-size: 14px; font-weight: 500; color: #333; }
.editor-file { font-size: 11.5px; color: #9aa3b2; }
.help { position: relative; background: #f7f8fb; border-radius: 8px; padding: 10px 12px; margin: 10px 0; }
.help p { margin: 0; max-width: 720px; font-size: 12px; line-height: 1.75; color: #6b7280; }
.help p + p { margin-top: 4px; }
.help.collapsed p + p { display: none; }
.help-toggle {
  position: absolute; top: 8px; right: 10px; font-size: 11.5px; color: #9aa3b2;
  background: none; border: none; cursor: pointer; font-family: inherit; padding: 2px 4px;
}
.help-toggle:hover { color: #4b5563; }
.code :deep(.n-input__textarea-el) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px; line-height: 1.9;
}
.code.invalid { border-color: #e3b3a8; }
.errors { margin-top: 8px; }
.errors-head { font-size: 12px; color: #b45309; padding-bottom: 2px; }
.error-row { display: flex; gap: 10px; font-size: 11.5px; color: #b45309; padding: 3px 6px; border-radius: 6px; cursor: pointer; }
.error-row:hover { background: #fdf6e9; }
.error-line { flex: 0 0 48px; color: #9aa3b2; }
.error-more { font-size: 11.5px; color: #9aa3b2; padding: 4px 6px 0 58px; cursor: pointer; }
.error-more:hover { color: #4b5563; }
.status { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
.status-text { font-size: 12px; color: #9aa3b2; }
.actions { margin-left: auto; }
</style>
