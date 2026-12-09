<template>
  <div class="coder-page">
    <header class="page-header">
      <div class="page-header-main">
        <NButton :title="$t('coder_page_back')" :aria-label="$t('coder_page_back')" @click="goBack">
          <template #icon><NIcon><ArrowBack /></NIcon></template>
        </NButton>
        <div class="page-title">
          {{ current?.name || 'SQL Coder' }}
          <span v-if="current">{{ current.dialect }} · SQL v{{ current.sql_version }}</span>
          <span v-if="subjectName" class="page-subject">{{ $t('coder_page_subject_meta', { name: subjectName }) }}</span>
        </div>
      </div>
      <div class="header-actions">
        <LanguageSwitcher />
        <NButton size="small" :disabled="!current || busy" @click="openHistory">{{ $t('coder_page_history') }}</NButton>
        <NButton size="small" :disabled="!current || busy" @click="openRegenerate">{{ $t('coder_page_regenerate') }}</NButton>
        <NButton size="small" @click="createVisible = true">{{ $t('coder_page_new_chat') }}</NButton>
      </div>
    </header>

    <div v-if="current" ref="workspaceRef" class="workspace" :style="{ '--sql-width': `${sqlWidth}%` }">
      <section class="sql-pane">
        <div class="section-title">{{ $t('coder_page_current_sql') }} <span>SQL v{{ current.sql_version }}</span></div>

        <!-- Show-diff entry is hidden for now; the implementation is kept so it can be restored:
        <div v-if="review.active" class="review-bar">
          <span class="rb-count">{{ review.changeActive
            ? $t('coder_review_bar_change', { n: reviewPending })
            : $t('coder_review_bar_local', { n: review.editedLines }) }}</span>
          <span v-if="review.changeActive" class="rb-legend"><i class="lg-model" />{{ $t('coder_review_legend_model') }}</span>
          <span v-if="review.edited" class="rb-legend"><i class="lg-user" />{{ $t('coder_review_legend_user') }}</span>
          <span class="rb-hint">{{ review.detailOpen ? $t('coder_review_readonly_hint')
            : (review.changeActive ? $t('coder_review_hint') : $t('coder_review_hint_local')) }}</span>
          <span class="rb-grow" />
          <template v-if="review.detailOpen">
            <button class="rb-mini" @click="jumpBlock(-1)">‹ {{ $t('coder_review_prev') }}</button>
            <button class="rb-mini" @click="jumpBlock(1)">{{ $t('coder_review_next') }} ›</button>
          </template>
          <button class="rb-mini" :disabled="!reviewResolvable || busy" @click="setDetail(!review.detailOpen)">
            {{ review.detailOpen ? $t('coder_review_hide') : $t('coder_review_show') }}
          </button>
        </div>

        -->

        <div class="sql-tools">
          <button :disabled="!editorSql" @click="copySql">{{ $t('coder_page_copy_sql') }}</button>
          <button :disabled="!editorSql.trim()" @click="formatEditor">{{ $t('coder_page_format') }}</button>
          <button :disabled="busy || !editorSql.trim()" @click="validateSql">
            {{ validating ? $t('coder_page_validating') : $t('coder_page_validate') }}
          </button>
          <span v-if="dirty && !review.active">{{ $t('coder_page_unsaved') }}</span>
          <span>{{ targetLabel }}</span>
          <button v-if="validation" @click="resultsVisible = !resultsVisible">
            {{ resultsVisible ? $t('coder_page_hide_result') : $t('coder_page_show_result') }}
          </button>
        </div>

        <div class="sql-editor">
          <SqlEditor ref="editorRef" v-model="editorSql" :dialect="current.dialect" :read-only="busy"
            :review="review" @selection="onSelection" @save="saveEditedSql().catch((error) => { stream.error = error.message })" />
        </div>
        <div class="sql-hint">{{ $t('coder_page_editor_hint') }}</div>

        <div v-if="resultsVisible" class="results-divider" role="separator" aria-orientation="horizontal"
          :aria-label="$t('coder_page_resize_vertical_aria')" @pointerdown="startResultsResize" />
        <div v-show="resultsVisible" class="coder-results" :style="{ height: `${resultsHeight}%` }">
          <DebugResult :sql="editorSql" :result="validation?.result" :error="validationError" :loading="validating" />
        </div>
      </section>

      <div class="drag-divider" role="separator" :aria-label="$t('coder_page_resize_aria')" @pointerdown="startResize" />

      <section class="chat-pane">
        <div class="section-title">Coder <span>{{ phaseLabel }}</span></div>
        <CoderChat ref="chatRef" v-model:mode="mode" v-model:coding-profile="codingProfile"
          :target-label="targetLabel" :messages="stream.messages" :busy="busy" :progress="stream.progress"
          :steps="stream.steps" :draft="stream.draft" :run-id="stream.runId" :streaming="stream.streaming"
          :stoppable="!validating && !saving && (stream.streaming || !!current.active_run_id)"
          :busy-label="validating ? $t('coder_page_validating') : saving ? $t('coder_page_saving') : $t('coder_page_submitting')"
          :memory="current.memory" :pending="current.pending" :error="streamError" @send="sendMessage" @clarify="sendClarification" @cancel="stopRun" />
      </section>
    </div>
    <div v-else class="empty-workspace">{{ $t('coder_page_empty') }}</div>

    <NModal v-model:show="historyVisible" preset="card" :title="$t('coder_page_history_title')"
      class="coder-modal" :style="modalStyle">
      <div class="modal-body">
        <NSelect v-model:value="historyId" :options="historyOptions" />
        <p v-if="historySummary">{{ historySummary }}</p>
        <p v-if="historyLoading">{{ $t('coder_page_history_loading') }}</p>
        <pre v-if="selectedRevision">{{ selectedRevision.content }}</pre>
        <NButton v-if="selectedRevision" :disabled="busy" @click="prepareRestore">{{ $t('coder_page_restore_in_chat') }}</NButton>
      </div>
    </NModal>

    <NModal v-model:show="regenerateVisible" preset="card" :title="$t('coder_page_regenerate_title')"
      class="coder-modal" :style="modalStyle">
      <div class="modal-body">
        <p>{{ $t('coder_page_regenerate_hint') }}</p>
        <NInput v-model:value="regenerateQuestion" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }"
          :placeholder="$t('coder_page_regenerate_question')" />
        <div class="modal-row">
          <NButton :disabled="busy || !regenerateQuestion.trim()" :loading="submitting" @click="runRegenerate('rerun')">
            {{ $t('coder_page_regenerate_rerun') }}
          </NButton>
          <NButton quaternary type="error" :disabled="busy || submitting" @click="runRegenerate('blank')">
            {{ $t('coder_page_regenerate_blank') }}
          </NButton>
        </div>
      </div>
    </NModal>

    <CreateWorkspace v-model:show="createVisible" :source-id="current?.source_id"
      :before-create="saveHandEditsBeforeCreate" @created="onWorkspaceCreated" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { ArrowBack } from '@vicons/ionicons5'
import { NButton, NIcon, NInput, NModal, NSelect, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { format as formatSql } from 'sql-formatter'
import { barSpans, countPending, reviewBlocks, userEditedLines } from '@/utils/sqlReview.js'
import { applyEvent, createStreamState } from '@/utils/stream.js'
import { coderSqlTarget } from '@/utils/commands.js'
import { request, streamRequest } from '@/api.js'
import SqlEditor from '@/components/SqlEditor.vue'
import CoderChat from '@/components/CoderChat.vue'
import CreateWorkspace from '@/components/CreateWorkspace.vue'
import LanguageSwitcher from '@/components/LanguageSwitcher.vue'
import DebugResult from '@/components/DebugResult.vue'

const route = useRoute()
const router = useRouter()
const { t, te, locale } = useI18n()
const message = useMessage()
const current = ref(null)
const editorSql = ref('')
const editorRef = ref(null)
const chatRef = ref(null)
const workspaceRef = ref(null)
const createVisible = ref(false)
const sqlWidth = ref(55)
const resultsHeight = ref(30)
const validating = ref(false)
const validation = ref(null)
const validationError = ref('')
const resultsVisible = ref(false)
const selection = ref({ start: 0, end: 0 })
const saving = ref(false)
const submitting = ref(false)
const mode = ref('ordinary')
const codingProfile = ref('general')
const databases = ref([])
const historyVisible = ref(false)
const regenerateVisible = ref(false)
const regenerateQuestion = ref('')
const revisions = ref([])
const historyId = ref(null)
const revisionDetail = ref(null)
const historyLoading = ref(false)
const modalStyle = { width: 'min(720px, 92vw)' }
const stream = reactive(createStreamState())
let controller = null
let disposed = false
let finishResize = null
let finishResultsResize = null
let historyRequest = 0

const formatterLanguage = (dialect) => {
  const value = String(dialect || '').toLowerCase()
  if (value.includes('postgres')) return 'postgresql'
  if (value.includes('sqlserver') || value.includes('mssql')) return 'transactsql'
  if (value.includes('oracle')) return 'plsql'
  return 'mysql'
}
const formatSqlText = (text, dialect) => {
  const raw = String(text ?? '')
  if (!raw.trim()) return raw
  try { return formatSql(raw, { language: formatterLanguage(dialect) }) } catch { return raw }
}
// Ordinary mode formats the output before display; plan mode keeps the model text verbatim.
const displaySql = (text, dialect, workspaceMode = mode.value) =>
  (workspaceMode === 'plan' ? String(text ?? '') : formatSqlText(text, dialect))
const cleanSql = computed(() => displaySql(current.value?.sql?.content || '', current.value?.dialect, current.value?.mode))
const dirty = computed(() => !!current.value && editorSql.value !== cleanSql.value)
const busy = computed(() => saving.value || validating.value || submitting.value || stream.streaming || Boolean(current.value?.active_run_id))

const subjectName = computed(() => {
  const hit = databases.value.find((item) => item.source_id === current.value?.source_id)
  return hit ? hit.label : (current.value?.source_id || '')
})

const lineOf = (offset, text) => text.slice(0, Math.min(offset, text.length)).split('\n').length
const targetLabel = computed(() => {
  const text = editorSql.value || ''
  if (selection.value.end > selection.value.start) {
    return t('coder_page_selection_lines', { version: current.value?.sql_version,
      start: lineOf(selection.value.start, text), end: lineOf(selection.value.end, text) })
  }
  return t('coder_page_target_current', { version: current.value?.sql_version || 0 })
})
const validationMatches = computed(() => validation.value && !dirty.value &&
  validation.value.evidence?.sql_version === current.value?.sql_version)
const verificationLabel = computed(() => {
  if (!validation.value) return t('coder_page_not_verified')
  if (!validationMatches.value) return t('coder_page_stale_verification')
  return validation.value.evidence.status === 'completed' ? t('coder_page_fragment_passed') : t('coder_page_fragment_failed')
})
const phaseLabel = computed(() => ({ awaiting_plan_review: t('coder_phase_awaiting_plan_review'),
  awaiting_clarification: t('coder_phase_awaiting_clarification'),
  planning: t('coder_phase_planning'),
  implementing: t('coder_phase_implementing', { version: current.value?.approved_plan_version || current.value?.plan_version || 0 }),
  ordinary: t('coder_phase_ordinary') })[current.value?.phase] || '')
const streamError = computed(() => {
  const key = stream.errorCode ? `coder_err_${stream.errorCode}` : ''
  return (key && te(key)) ? t(key) : stream.error
})

// -- Model-change review: green/blue markers, expandable diff, purple bars for user edits --
const review = reactive({
  active: false, changeActive: false, detailOpen: false, edited: false, editedLines: 0,
  baseContent: '', changeContent: '', baseline: '', blocks: [], decisions: {}
})
const reviewPending = computed(() => countPending(review.blocks, review.decisions))
const reviewResolvable = computed(() => reviewPending.value > 0 || review.edited)

const applyReviewMarks = () => { editorRef.value?.refreshUserMarks() }
const exitReview = () => {
  review.active = false; review.changeActive = false; review.detailOpen = false; review.edited = false
  review.blocks = []; review.decisions = {}; review.changeContent = ''; review.editedLines = 0
  review.baseContent = current.value?.sql?.content ?? ''
  review.baseline = review.baseContent
}
const setDetail = (open) => {
  if (!review.active) return
  review.detailOpen = reviewResolvable.value && open
}
const jumpBlock = (direction) => {
  const editor = editorRef.value
  if (!editor) return
  const cursor = editor.cursor()
  const currentLine = lineOf(cursor.start, editorSql.value)
  const pending = review.blocks.filter((block) => review.decisions[block.id] === undefined)
  if (!pending.length) return
  const target = direction > 0
    ? pending.find((block) => block.startLine > currentLine) || pending[0]
    : [...pending].reverse().find((block) => block.startLine < currentLine) || pending[pending.length - 1]
  editor.jumpTo(target.startLine)
}

const syncReview = async (workspace) => {
  const change = workspace?.last_change && typeof workspace.last_change === 'object' ? workspace.last_change : null
  const changeContent = displaySql(workspace.sql?.content ?? '', workspace.dialect, workspace.mode)
  if (!change) {
    review.changeActive = false
    review.blocks = []; review.decisions = {}
    review.changeContent = ''
    review.baseContent = changeContent
    review.baseline = changeContent
    if (!review.edited) { review.active = false; review.detailOpen = false }
    applyReviewMarks()
    return
  }
  const baseContent = displaySql(change.base_content ?? '', workspace.dialect, workspace.mode)
  const fresh = !review.changeActive || review.baseContent !== baseContent || review.changeContent !== changeContent
  if (fresh) {
    review.active = true; review.changeActive = true
    review.detailOpen = false; review.edited = false
    review.baseContent = baseContent
    review.changeContent = changeContent
    review.baseline = changeContent
    review.decisions = {}
    review.blocks = reviewBlocks(baseContent, changeContent)
    editorSql.value = changeContent
  }
  await nextTick()
  editorRef.value?.refreshUserMarks()
}
// User-edit bars are recomputed inside the editor; this only syncs the review bar and its text.
const refreshLocalReview = () => {
  if (review.changeActive) return
  const baseline = review.baseline
  const lines = baseline ? userEditedLines(baseline, editorSql.value) : []
  review.edited = lines.length > 0
  review.editedLines = lines.length
  review.active = review.changeActive || review.edited
}
watch(editorSql, refreshLocalReview)

const onSelection = (range) => { selection.value = range }

watch(() => [current.value?.id, current.value?.memory?.status], ([id, status], previous, onCleanup) => {
  if (!id || !['pending', 'running'].includes(status)) return
  let active = true
  let timer
  const pollMemory = async () => {
    try {
      const value = await request.get(`/sql_coder/workspaces/${id}`)
      if (!active || disposed || current.value?.id !== id) return
      current.value.memory = value.memory
      if (['pending', 'running'].includes(value.memory?.status)) timer = setTimeout(pollMemory, 2000)
    } catch {
      // The next workspace refresh can recover this auxiliary status.
    }
  }
  timer = setTimeout(pollMemory, 1500)
  onCleanup(() => { active = false; clearTimeout(timer) })
})

const loadWorkspace = async (id) => {
  try {
    current.value = await request.get(`/sql_coder/workspaces/${id}`)
    exitReview()
    // The editor always holds the committed version; the diff is rebuilt from last_change.
    editorSql.value = displaySql(current.value.sql?.content || '', current.value.dialect, current.value.mode)
    validation.value = null
    validationError.value = ''
    resultsVisible.value = false
    selection.value = { start: 0, end: 0 }
    mode.value = current.value.mode || 'ordinary'
    codingProfile.value = current.value.coding_profile || 'general'
    Object.assign(stream, createStreamState(current.value.messages))
    Object.assign(stream.steps, current.value.steps || {})
    stream.pending = current.value.pending
    chatRef.value?.resetIntent()
    await nextTick()
    await syncReview(current.value)
    if (current.value.active_run_id) {
      stream.runId = current.value.active_run_id
      stream.streaming = true
      monitorRun(current.value.active_run_id)
    }
  } catch (error) {
    stream.error = error.message
  }
}

const syncMetadata = async () => {
  if (!current.value || disposed) return
  const previous = current.value.memory
  const value = await request.get(`/sql_coder/workspaces/${current.value.id}`)
  // The receipt lands before the archiving job is dispatched. A status read in that gap still
  // describes the round before, so keep this turn's quiet state instead of resurrecting it.
  if (stream.terminal && previous?.status === 'idle' && value.memory?.status === 'done') {
    value.memory = previous
  }
  current.value = value
  stream.pending = current.value.pending
  for (const [runId, steps] of Object.entries(current.value.steps || {})) {
    if (!stream.steps[runId] || !stream.steps[runId].length) stream.steps[runId] = steps
  }
  codingProfile.value = current.value.coding_profile || 'general'
  await syncReview(current.value)
}

const saveEditedSql = async (alignSelection = false) => {
  if (!current.value) return
  // The editor holds the formatted text, the version store may hold the raw one. A selection is
  // reported in editor coordinates, so a scoped debug first commits the editor text as it stands;
  // an unscoped run needs no extra version.
  const needsAlign = alignSelection && editorSql.value !== (current.value.sql?.content || '')
  if (!dirty.value && !needsAlign) return
  saving.value = true
  try {
    const updated = await request.put(`/sql_coder/workspaces/${current.value.id}/sql`,
      { base_sql_version: current.value.sql_version, content: editorSql.value })
    current.value = updated
    exitReview()
    editorSql.value = displaySql(updated.sql?.content || '', updated.dialect, updated.mode)
  } finally { saving.value = false }
}

const sendMessage = async (content, extra = {}) => {
  if (!current.value || busy.value) return
  const body = {
    content,
    mode: extra.mode || mode.value,
    coding_profile: extra.coding_profile || codingProfile.value,
    request_intent: extra.request_intent || 'auto',
    language: locale.value === 'zh-CN' ? 'chinese' : 'english'
  }
  if (extra.hook_action) body.hook_action = extra.hook_action === 'cancel'
    ? 'cancel_pending' : extra.hook_action
  if (extra.clarification_answers) body.clarification_answers = extra.clarification_answers
  const previousRunId = stream.runId
  submitting.value = true
  try {
    await saveEditedSql()
  } catch (error) {
    stream.error = error.message
    submitting.value = false
    return
  }
  stream.terminal = false
  stream.error = ''
  stream.errorCode = ''
  if (content) {
    stream.messages.push({ role: 'user', message_id: `local_${Date.now()}`, run_id: '', content, ended: true })
  }
  controller = new AbortController()
  try {
    await streamRequest(`/sql_coder/workspaces/${current.value.id}/messages`, body, (event) => {
      applyEvent(stream, event, current.value)
    }, controller.signal)
  } catch (error) {
    if (!disposed) stream.error = error.message
  } finally {
    submitting.value = false
    stream.streaming = false
    if (!disposed && current.value) await syncMetadata()
    if (!disposed && ['run.completed', 'run.cancelled'].includes(stream.terminalType)) chatRef.value?.resetIntent()
    if (previousRunId && previousRunId !== stream.runId) stream.runId = stream.runId || previousRunId
  }
}

const openRegenerate = () => {
  regenerateQuestion.value = current.value?.origin?.question || ''
  regenerateVisible.value = true
}

// Start-over returns the window to the state before the first question: clear the local view
// first, then rebuild from the event stream, otherwise stale messages and deleted drafts linger.
const runRegenerate = async (action) => {
  if (!current.value || busy.value) return
  const windowId = current.value.id
  regenerateVisible.value = false
  submitting.value = true
  Object.assign(stream, createStreamState())
  Object.assign(stream.steps, {})
  editorSql.value = ''
  validation.value = null
  validationError.value = ''
  resultsVisible.value = false
  exitReview()
  controller = new AbortController()
  try {
    await streamRequest(`/sql_coder/workspaces/${windowId}/regenerate`,
      { action, question: regenerateQuestion.value }, (event) => {
        applyEvent(stream, event, current.value)
      }, controller.signal)
  } catch (error) {
    if (!disposed) stream.error = error.message
  } finally {
    submitting.value = false
    stream.streaming = false
    if (!disposed) await loadWorkspace(windowId)
  }
}

const sendClarification = async (reply) => {
  if (reply.hook_id !== current.value?.pending?.hook_id) {
    stream.error = t('coder_chat_clarification_changed')
    return
  }
  mode.value = current.value.mode
  await sendMessage(reply.content, { mode: current.value.mode, clarification_answers: reply.clarification_answers })
}

const monitorRun = async (runId) => {
  const workspaceId = current.value?.id
  for (let attempt = 0; attempt < 160; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1500))
    if (disposed || current.value?.id !== workspaceId) return
    let status
    try {
      status = await request.get(`/sql_coder/workspaces/${workspaceId}/runs/${runId}`)
    } catch (error) {
      stream.error = error.message
      stream.streaming = false
      return
    }
    if (status.status !== 'running') {
      await syncMetadata()
      if (current.value?.id === workspaceId) {
        stream.messages = [...current.value.messages]
        Object.assign(stream.steps, current.value.steps || {})
        stream.streaming = false
        stream.terminal = true
        stream.terminalType = status.status === 'cancelled' ? 'run.cancelled'
          : status.status === 'partial' ? 'run.partial' : 'run.completed'
        stream.runId = ''
      }
      return
    }
  }
}
const stopRun = async () => {
  if (!stream.runId) return
  try {
    await request.post(`/sql_coder/workspaces/${current.value.id}/runs/${stream.runId}/cancel`, {})
    stream.progress = t('coder_chat_stopping')
    if (!stream.streaming) await monitorRun(stream.runId)
  } catch (error) { stream.error = error.message }
}

const copySql = async () => {
  await navigator.clipboard.writeText(editorSql.value)
  message.success(t('coder_chat_sql_copied'))
}
const formatEditor = async () => {
  if (!editorSql.value.trim()) return
  const range = selection.value
  const dialect = current.value?.dialect
  try {
    if (range.end > range.start) {
      const formatted = formatSqlText(editorSql.value.slice(range.start, range.end), dialect)
      editorSql.value = editorSql.value.slice(0, range.start) + formatted + editorSql.value.slice(range.end)
      await nextTick()
      editorRef.value?.applySelection(range.start, range.start + formatted.length)
    } else {
      const formatted = formatSqlText(editorSql.value, dialect)
      editorSql.value = formatted
      await nextTick()
      editorRef.value?.applySelection(range.start, range.start)
    }
    message.success(t('coder_page_formatted'))
  } catch (error) { stream.error = error.message }
}

const validateSql = async () => {
  if (busy.value) return
  validating.value = true
  resultsVisible.value = true
  validationError.value = ''
  try {
    const scoped = Boolean(selection.value && selection.value.end > selection.value.start)
    await saveEditedSql(scoped)
    const snapshot = current.value
    const target = coderSqlTarget(snapshot.sql?.content || '', snapshot.sql_version, selection.value)
    const response = await request.post(`/sql_coder/workspaces/${snapshot.id}/debug`,
      { base_sql_version: snapshot.sql_version, target })
    validation.value = response
  } catch (error) {
    validationError.value = error.message
    validation.value = { evidence: { status: 'failed', sql_version: current.value?.sql_version }, result: null }
  } finally { validating.value = false }
}

const openHistory = async () => {
  try { await saveEditedSql() } catch (error) { stream.error = error.message; return }
  revisionDetail.value = null
  revisions.value = await request.get(`/sql_coder/workspaces/${current.value.id}/revisions?metadata_only=true`)
  historyId.value = revisions.value[0]?.id || null
  historyVisible.value = true
}
const historyOptions = computed(() => revisions.value.map((item) => ({
  label: `${String(item.kind).toUpperCase()} v${item.version} · ${item.summary || item.instruction || ''}`,
  value: item.id
})))
const selectedRevision = computed(() => revisionDetail.value)
const historySummary = computed(() => revisions.value.find((item) => item.id === historyId.value)?.summary || '')
const loadHistoryRevision = async () => {
  const item = revisions.value.find((entry) => entry.id === historyId.value)
  const token = ++historyRequest
  revisionDetail.value = null
  if (!item) return
  historyLoading.value = true
  try {
    const result = await request.get(`/sql_coder/workspaces/${current.value.id}/revisions?kind=${item.kind}&version=${item.version}`)
    if (token === historyRequest && !disposed) revisionDetail.value = result?.[0] || null
  } catch (error) {
    if (token === historyRequest && !disposed) message.error(error.message)
  } finally {
    if (token === historyRequest) historyLoading.value = false
  }
}
watch([historyId, historyVisible], () => {
  if (historyVisible.value) loadHistoryRevision()
  else { historyRequest++; historyLoading.value = false }
})
const prepareRestore = () => {
  const item = selectedRevision.value
  mode.value = item.kind === 'plan' ? 'plan' : 'ordinary'
  chatRef.value?.fill(t('coder_chat_restore_fill', { kind: item.kind === 'plan'
    ? t('coder_chat_restore_plan') : 'SQL', version: item.version }))
  historyVisible.value = false
}

const goBack = () => { router.push({ name: 'list' }) }
const saveHandEditsBeforeCreate = async () => {
  try {
    await saveEditedSql()
    return true
  } catch (error) {
    stream.error = error.message
    return false
  }
}
const onWorkspaceCreated = (item) => {
  if (!item?.id) return
  createVisible.value = false
  router.push({ name: 'workspace', params: { id: item.id } })
}

const startResize = (event) => {
  event.preventDefault()
  const move = (item) => {
    const rect = workspaceRef.value.getBoundingClientRect()
    sqlWidth.value = Math.min(75, Math.max(30, (item.clientX - rect.left) / rect.width * 100))
  }
  finishResize?.()
  finishResize = () => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', finishResize)
  }
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', finishResize, { once: true })
}
const startResultsResize = (event) => {
  event.preventDefault()
  const pane = event.currentTarget.parentElement
  const move = (item) => {
    const rect = pane.getBoundingClientRect()
    const percent = ((rect.bottom - item.clientY) / rect.height) * 100
    resultsHeight.value = Math.min(65, Math.max(15, percent))
  }
  finishResultsResize?.()
  finishResultsResize = () => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', finishResultsResize)
  }
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', finishResultsResize, { once: true })
}

const releaseWorkspace = async () => {
  controller?.abort()
  controller = null
  stream.streaming = false
  stream.runId = ''
}
onBeforeRouteUpdate(async (to) => {
  if (String(to.params.id) === String(current.value?.id)) return true
  if (dirty.value) {
    try { await saveEditedSql() } catch (error) { stream.error = error.message; return false }
  }
  await releaseWorkspace()
  return true
})
onBeforeRouteLeave(async () => {
  if (dirty.value) {
    try { await saveEditedSql() } catch (error) { stream.error = error.message; return false }
  }
  await releaseWorkspace()
  return true
})
watch(() => route.params.id, (id) => { if (id) loadWorkspace(id) })
onMounted(async () => {
  if (route.params.id) await loadWorkspace(route.params.id)
  databases.value = await request.get('/sql_coder/databases').catch(() => [])
})
onBeforeUnmount(() => {
  disposed = true
  controller?.abort()
  finishResize?.()
  finishResultsResize?.()
})
</script>

<style scoped>
.coder-page { display: flex; flex-direction: column; height: 100%; min-height: 0; width: 100%; border-radius: 14px;
  background: #fff; overflow: hidden; color: #242b3c; }
.page-header { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 14px 20px;
  border-bottom: 1px solid #edf0f5; }
.page-title { font-size: 17px; font-weight: 600; white-space: nowrap; }
.page-title span { font-size: 11px; color: #9199a9; margin-left: 10px; font-weight: 400; }
.page-title .page-subject { color: #6f7a8d; }
.header-actions { display: flex; align-items: center; gap: 8px; }
.page-header-main { display: flex; align-items: center; gap: 10px; min-width: 0; }
.page-header-main .page-title { overflow: hidden; text-overflow: ellipsis; }
.sql-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 8px 14px; font-size: 11px; color: #78849b; }
.review-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 7px 14px; background: #eef4ff;
  font-size: 12px; color: #0d4ea8; }
.review-bar .rb-count { font-weight: 600; }
.review-bar .rb-hint { color: #6b7688; font-size: 11px; }
.review-bar .rb-legend { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; color: #6b7688; }
.review-bar .rb-legend i { width: 3px; height: 12px; border-radius: 1px; }
.review-bar .rb-legend .lg-model { background: #0d4ea8; }
.review-bar .rb-legend .lg-user { background: #8b5cf6; }
.review-bar .rb-grow { flex: 1; }
.review-bar button { border: 1px solid #c9d8f5; border-radius: 6px; background: #fff; color: #0d4ea8;
  padding: 3px 10px; font-size: 11.5px; cursor: pointer; }
.review-bar button:disabled { opacity: .45; cursor: default; }
.sql-tools button { border: 1px solid #d6e2f8; border-radius: 5px; background: #f4f8ff; padding: 4px 8px;
  color: #1875ff; cursor: pointer; }
.sql-tools button:disabled { opacity: .5; cursor: default; }
.coder-results { flex: 0 0 auto; min-height: 160px; overflow: auto; }
.results-divider { height: 7px; flex: none; cursor: row-resize; background: #f7f8fb; }
.results-divider:hover { background: #dfeaff; }
.workspace { display: flex; flex: 1; min-height: 0; }
.sql-pane { display: flex; flex-direction: column; width: var(--sql-width); min-width: 0; }
.section-title { height: 48px; flex: none; display: flex; align-items: center; gap: 10px; padding: 0 20px;
  font-size: 13px; font-weight: 600; }
.section-title span { color: #929aad; font-size: 11px; font-weight: 400; }
.sql-editor { flex: 1; min-height: 0; margin: 0 10px 0 16px; border-radius: 10px; overflow: hidden; }
.sql-hint { padding: 10px 20px; color: #929aad; font-size: 11px; }
.drag-divider { width: 7px; flex: none; cursor: col-resize; background: #f7f8fb; }
.drag-divider:hover { background: #dfeaff; }
.chat-pane { display: flex; flex-direction: column; flex: 1; min-width: 0; min-height: 0; }
.chat-pane > .coder-chat { flex: 1; min-height: 0; }
.empty-workspace { margin: auto; color: #929aad; padding: 40px; }
.coder-modal { border-radius: 14px; }
.modal-body { display: flex; flex-direction: column; gap: 12px; }
.modal-body p { margin: 0; font-size: 12px; line-height: 1.6; color: #78849b; overflow-wrap: anywhere; }
.modal-body pre { margin: 0; padding: 14px 16px; max-height: 52vh; overflow: auto; background: #f4f5f9;
  border: 1px solid #e6eaf2; border-radius: 10px; font-size: 12px; line-height: 1.65; white-space: pre-wrap;
  overflow-wrap: anywhere; }
.modal-body .n-button { align-self: flex-start; }
.modal-row { display: flex; gap: 8px; }
@media (max-width: 900px) {
  .page-header { flex-wrap: wrap; }
  .workspace { flex-direction: column; overflow: auto; }
  .sql-pane { width: 100%; min-height: 300px; height: 40%; flex: none; }
  .chat-pane { min-height: 450px; }
  .drag-divider { display: none; }
}
</style>
