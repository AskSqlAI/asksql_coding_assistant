<template>
  <section class="coder-chat">
    <div ref="scrollRef" class="chat-content" @scroll="onScroll">
      <div v-if="!blocks.length" class="chat-welcome">
        <strong>{{ $t('coder_chat_welcome_title') }}</strong>
        <p>{{ $t('coder_chat_welcome_body') }}</p>
      </div>

      <CoderRun v-for="block in blocks" :key="block.key" :user="block.user" :messages="block.messages"
        :steps="stepsOf(block)" :live="isLive(block)" :waiting="waitingOf(block)"
        :draft="isLive(block) ? draftText : ''" />

      <p v-if="memoryStatus" class="memory-status" :class="memory?.status">{{ $t(memoryStatus) }}</p>
      <div v-if="error" class="chat-error">{{ error }}</div>
    </div>

    <button v-if="!stick" type="button" class="jumplatest" @click="scrollToBottom">{{ $t('coder_chat_back_to_latest') }}</button>

    <div v-if="planReview" class="wait-bar">
      <span class="txt">{{ pending.revision_requested ? $t('coder_chat_pending_revising') : $t('coder_chat_pending_review') }}</span>
      <button v-if="mode === 'plan' && !pending.revision_requested" type="button" class="bar-primary"
        @click="emit('send', '', { hook_action: 'approve_plan' })">{{ $t('coder_chat_approve_plan') }}</button>
      <button type="button" class="bar-quiet" @click="cancelWait">{{ $t('coder_chat_cancel_wait') }}</button>
    </div>

    <div class="composer-slot">
      <CoderClarification v-if="clarifying" :checkpoint="pending" :busy="busy" :error="error"
        @submit="emit('clarify', $event)" @cancel="cancelWait" />
      <div v-else class="composer">
        <div v-if="menuOpen" class="coder-command-menu" role="listbox" :aria-label="$t('coder_chat_command_menu')">
          <template v-for="group in filteredGroups" :key="group.key">
            <div class="menu-group"><span class="menu-group-title">{{ $t(group.key) }}</span><i /></div>
            <button v-for="item in group.items" :key="item.id" type="button" role="option"
              :aria-selected="flatIndexOf(item.id) === commandIndex" :class="{ active: flatIndexOf(item.id) === commandIndex }"
              @mouseenter="commandIndex = flatIndexOf(item.id)" @mousedown.prevent @click="selectCommand(item.id)">
              <strong>{{ item.label }}</strong><span>{{ $t(item.descKey) }}</span>
            </button>
          </template>
          <span v-if="!filteredCommands.length" class="menu-empty">{{ $t('coder_chat_command_not_found') }}</span>
        </div>
        <div v-if="codingProfile === 'sp' || intent !== 'auto'" class="chips">
          <span v-if="codingProfile === 'sp'" class="chip"><b>SP</b> {{ $t('coder_chat_sp_profile') }}
            <button type="button" :disabled="busy || !!pending?.hook_id" :title="$t('coder_chat_remove')"
              @click="emit('update:codingProfile', 'general')">×</button>
          </span>
          <span v-if="intent !== 'auto'" class="chip"><b>{{ intent === 'sql_fix' ? $t('coder_intent_fix') : $t('coder_intent_explain') }}</b>
            <button type="button" :disabled="busy" :title="$t('coder_chat_remove')" @click="intent = 'auto'">×</button>
          </span>
          <span class="chip plain">{{ $t('coder_chat_target_prefix') }}{{ targetLabel || $t('coder_chat_target_current') }}</span>
        </div>
        <textarea ref="inputRef" v-model="text" :disabled="busy" :placeholder="placeholder"
          :aria-expanded="menuOpen" :aria-label="$t('coder_chat_input_aria')" @keydown="onKeydown"
          @compositionstart="composing = true" @compositionend="composing = false" />
        <div v-if="commandError" class="chat-error">{{ commandError }}</div>
        <div class="composer-footer">
          <span class="mode-seg">
            <NTooltip placement="top" :disabled="busy || !!pending?.hook_id">
              <template #trigger>
                <button type="button" :class="{ on: mode !== 'plan' }" :disabled="busy || !!pending?.hook_id"
                  @click="emit('update:mode', 'ordinary')">{{ $t('coder_chat_mode_normal') }}</button>
              </template>
              {{ $t('coder_chat_mode_normal_hint') }}
            </NTooltip>
            <NTooltip placement="top" :disabled="busy || !!pending?.hook_id">
              <template #trigger>
                <button type="button" :class="{ on: mode === 'plan' }" :disabled="busy || !!pending?.hook_id"
                  @click="emit('update:mode', 'plan')">{{ $t('coder_chat_mode_plan') }}</button>
              </template>
              {{ $t('coder_chat_mode_plan_hint') }}
            </NTooltip>
          </span>
          <span class="composer-hint">{{ $t('coder_chat_composer_hint') }}</span>
          <button v-if="busy && stoppable" type="button" class="send-button stop-button" @click="emit('cancel')">{{ $t('coder_chat_stop') }}</button>
          <button v-else-if="busy" type="button" class="send-button" disabled>{{ busyLabel || $t('coder_chat_busy') }}</button>
          <button v-else type="button" class="send-button" :disabled="!text.trim() && intent === 'auto'" @click="send">{{ $t('coder_chat_send') }}</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { NTooltip } from 'naive-ui'
import { coderCommandGroups, coderCommands, parseCoderCommands } from '@/utils/commands.js'
import CoderClarification from './CoderClarification.vue'
import CoderRun from './CoderRun.vue'

const { t } = useI18n()
const props = defineProps({
  messages: { type: Array, default: () => [] }, pending: { type: Object, default: null },
  memory: { type: Object, default: null },
  busy: Boolean, progress: { type: String, default: '' }, error: { type: String, default: '' },
  mode: { type: String, default: 'ordinary' }, codingProfile: { type: String, default: 'general' },
  targetLabel: { type: String, default: '' }, stoppable: { type: Boolean, default: true },
  busyLabel: { type: String, default: '' },
  steps: { type: Object, default: () => ({}) }, draft: { type: Object, default: null },
  runId: { type: String, default: '' }, streaming: { type: Boolean, default: false }
})
const emit = defineEmits(['send', 'clarify', 'cancel', 'update:mode', 'update:codingProfile'])

// The memory line belongs to the moment archiving starts, not to the conversation: while a run
// streams it would just repeat "saved" from the round before, so it waits for the turn to end.
const memoryStatus = computed(() => {
  if (!props.memory?.enabled || props.memory.status === 'idle') return ''
  return `coder_memory_${props.memory.status}`
})
const clarifying = computed(() => props.pending?.hook_type === 'coder_clarification')
const planReview = computed(() => props.pending?.hook_type === 'coder_plan_review')
const inputRef = ref(null)
const text = ref('')
const intent = ref('auto')
const menuOpen = ref(false)
const commandIndex = ref(0)
const commandError = ref('')
const composing = ref(false)

const placeholder = computed(() => (props.codingProfile === 'sp'
  ? t('coder_chat_input_placeholder_sp') : t('coder_chat_input_placeholder')))

const EMPTY_STEPS = []
const blocks = computed(() => {
  const groups = []
  let pendingUser = null
  for (const message of props.messages) {
    if (message.role === 'user') { pendingUser = message; continue }
    const key = message.run_id || 'legacy'
    let group = groups[groups.length - 1]
    if (!group || group.key !== key) {
      group = { key, runId: message.run_id || '', user: pendingUser, messages: [] }
      pendingUser = null
      groups.push(group)
    }
    group.messages.push(message)
  }
  if (pendingUser) groups.push({ key: `user-${pendingUser.message_id}`, runId: '', user: pendingUser, messages: [] })
  if (props.streaming && props.runId && !groups.some((group) => group.runId === props.runId)) {
    groups.push({ key: props.runId, runId: props.runId, user: null, messages: [] })
  }
  return groups
})
const isLive = (block) => props.streaming && !!block.runId && block.runId === props.runId
const stepsOf = (block) => (block.runId && props.steps?.[block.runId]) || EMPTY_STEPS
const waitingOf = (block) => {
  if (!props.pending?.hook_id) return ''
  const last = blocks.value[blocks.value.length - 1]
  if (last !== block) return ''
  return props.pending.hook_type === 'coder_plan_review' ? 'review' : 'clarification'
}
const draftText = ref(props.draft?.content || '')
let draftFrame = 0
watch(() => props.draft?.content, () => {
  if (draftFrame) return
  draftFrame = requestAnimationFrame(() => {
    draftFrame = 0
    draftText.value = props.draft?.content || ''
  })
})

const cancelWait = () => emit('send', t('coder_chat_cancel_wait'),
  { mode: props.pending?.hook_type === 'coder_plan_review' ? 'plan' : props.mode, hook_action: 'cancel_pending' })

const filteredGroups = computed(() => {
  const query = text.value.match(/^\/([a-z_]*)$/i)?.[1]?.toLowerCase() || ''
  return coderCommandGroups
    .map((group) => ({ key: group.key, items: group.items.filter((item) => item.id.includes(query)) }))
    .filter((group) => group.items.length)
})
const filteredCommands = computed(() => filteredGroups.value.flatMap((group) => group.items))
const flatIndexOf = (id) => filteredCommands.value.findIndex((item) => item.id === id)
watch(text, () => { menuOpen.value = /^\/[a-z_]*$/i.test(text.value); commandIndex.value = 0; commandError.value = '' })
const choose = (id) => {
  if (id === 'sp' && props.pending?.hook_id) {
    commandError.value = t('coder_chat_pending_blocks_config')
    return false
  }
  if (id === 'sp') emit('update:codingProfile', 'sp')
  else intent.value = id
  return true
}
const selectCommand = (id) => {
  if (props.busy || !choose(id)) return
  if (/^\/[a-z_]*$/i.test(text.value)) text.value = ''
  menuOpen.value = false
  nextTick(() => inputRef.value?.focus())
}
const onKeydown = (event) => {
  if (composing.value || event.isComposing || event.keyCode === 229) return
  if (menuOpen.value && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
    event.preventDefault()
    const count = filteredCommands.value.length
    if (count) commandIndex.value = (commandIndex.value + (event.key === 'ArrowDown' ? 1 : -1) + count) % count
  } else if (menuOpen.value && ['Enter', 'Tab'].includes(event.key)) {
    event.preventDefault()
    const selected = filteredCommands.value[commandIndex.value]
    if (selected) selectCommand(selected.id)
  } else if (menuOpen.value && event.key === 'Escape') {
    event.preventDefault(); menuOpen.value = false
  } else if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault(); send()
  }
}

const scrollRef = ref(null)
const stick = ref(true)
let scrollProbeFrame = 0
const onScroll = () => {
  if (scrollProbeFrame) return
  scrollProbeFrame = requestAnimationFrame(() => {
    scrollProbeFrame = 0
    const el = scrollRef.value
    if (el) stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 120
  })
}
const scrollToBottom = () => {
  const el = scrollRef.value
  if (el) el.scrollTop = el.scrollHeight
  stick.value = true
}
let followFrame = 0
watch(() => [props.messages.length, props.draft?.content], () => {
  if (!stick.value || followFrame) return
  followFrame = requestAnimationFrame(() => {
    followFrame = 0
    scrollToBottom()
  })
})

// A command on its own is a complete request: /sql_explain or /sql_fix about the current SQL.
// Without a default the page would send an empty instruction, so the command menu selection
// would need a second typed message before Enter did anything.
const INTENT_DEFAULT = { sql_fix: 'coder_intent_fix_default', sql_explain: 'coder_intent_explain_default' }

const send = () => {
  if (props.busy) return
  const raw = text.value.trim()
  const parsed = parseCoderCommands(raw)
  if (parsed.unknown) {
    commandError.value = t('coder_chat_unknown_command', { name: parsed.unknown })
    return
  }
  if (!raw && intent.value === 'auto') return
  let profile = props.codingProfile
  let nextIntent = intent.value
  for (const id of parsed.commands) {
    if (id === 'sp') profile = 'sp'
    else nextIntent = id
  }
  if (profile !== props.codingProfile) emit('update:codingProfile', profile)
  let content = parsed.content || ''
  if (!content && nextIntent !== 'auto' && INTENT_DEFAULT[nextIntent]) {
    content = String(t(INTENT_DEFAULT[nextIntent])).trim()
  }
  if (!content && nextIntent === intent.value) return
  const extra = { mode: props.mode, coding_profile: profile, request_intent: nextIntent }
  text.value = ''
  menuOpen.value = false
  intent.value = 'auto'
  commandError.value = ''
  emit('send', content, extra)
}
const fill = (value) => {
  text.value = value
  nextTick(() => inputRef.value?.focus())
}
const resetIntent = () => { intent.value = 'auto'; commandError.value = '' }
defineExpose({ fill, resetIntent })
</script>

<style scoped>
.coder-chat { position: relative; display: flex; flex-direction: column; height: 100%; min-height: 0; overflow: hidden; }
.chat-content { flex: 1; min-height: 0; overflow: auto; padding: 4px 22px 20px; }
.chat-welcome { color: #828b9c; padding: 40px 2px; line-height: 1.9; }
.chat-welcome strong { font-weight: 500; color: #5a6479; }
.chat-error { color: #b14343; font-size: 12.5px; padding: 8px 0; }
.jumplatest { position: absolute; left: 50%; transform: translateX(-50%); bottom: 12px; z-index: 3;
  background: #fff; border: 1px solid #e6e9f0; border-radius: 20px; padding: 4px 13px; font: inherit; font-size: 11.5px;
  color: #5a6479; cursor: pointer; box-shadow: 0 2px 8px rgba(24, 34, 60, .12); }
.wait-bar { display: flex; align-items: center; gap: 10px; margin: 0 22px 12px; background: #eef4ff; border-radius: 10px; padding: 10px 14px; }
.wait-bar .txt { flex: 1; font-size: 12.5px; color: #0d4ea8; }
.wait-bar button { border: 0; border-radius: 8px; padding: 6px 12px; font: inherit; font-size: 12.5px; cursor: pointer; }
.wait-bar .bar-primary { background: #1875ff; color: #fff; font-weight: 500; }
.wait-bar .bar-quiet { background: transparent; color: #828b9c; }
.composer-slot { margin: 0 22px 16px; }
.composer { border: 1px solid #e6e9f0; border-radius: 12px; background: #fff; transition: border-color .15s, box-shadow .15s; }
.composer:focus-within { border-color: #c9d8f5; box-shadow: 0 0 0 3px rgba(24, 117, 255, .07); }
.coder-command-menu { margin: 10px 10px 0; max-height: 268px; overflow: auto; background: #fff;
  border: 1px solid #d7e0f0; border-radius: 12px; padding: 6px; box-shadow: 0 12px 26px rgba(24, 43, 90, .13); }
.menu-group { display: flex; align-items: center; gap: 8px; padding: 8px 8px 5px; }
.menu-group-title { font-size: 10.5px; font-weight: 600; color: #40506b; background: #eef2f9;
  border-radius: 5px; padding: 2px 8px; white-space: nowrap; }
.menu-group i { flex: 1; height: 1px; background: #e8ecf4; }
.coder-command-menu button { display: flex; gap: 10px; align-items: baseline; width: 100%; text-align: left; border: 0; border-radius: 8px;
  background: transparent; padding: 8px 10px; font: inherit; cursor: pointer; }
.coder-command-menu button.active { background: #e8f0ff; box-shadow: inset 0 0 0 1px #bcd2f7; }
.coder-command-menu span { color: #66718a; font-size: 11px; }
.coder-command-menu strong { font: 600 12.5px "Roboto Mono", monospace; color: #0d4ea8; }
.coder-command-menu .menu-empty { display: block; padding: 10px; color: #8b95a7; font-size: 11.5px; }
.chips { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 11px 13px 0; }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; border-radius: 6px; padding: 3px 8px;
  background: #eef4ff; color: #0d4ea8; }
.chip b { font-weight: 500; }
.chip button { border: 0; background: transparent; color: inherit; cursor: pointer; font-size: 13px; line-height: 1; padding: 0; }
.chip button:disabled { opacity: .45; cursor: default; }
.chip.plain { background: #f7f8fa; color: #828b9c; }
.composer textarea { width: 100%; min-height: 58px; max-height: 170px; resize: vertical; border: 0; outline: 0; background: transparent;
  font: inherit; font-size: 13px; line-height: 1.7; padding: 9px 13px; color: #242b3c; }
.composer textarea::placeholder { color: #a2aab8; }
.composer-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; row-gap: 8px; padding: 0 11px 11px; }
.mode-seg { display: inline-flex; background: #e8ecf4; border-radius: 8px; padding: 3px; gap: 2px; }
.mode-seg button { position: relative; border: 0; background: transparent; color: #5c6678; font: inherit; font-size: 12px;
  padding: 4px 12px; border-radius: 6px; cursor: pointer; }
.mode-seg button.on { background: #1875ff; color: #fff; font-weight: 600; box-shadow: 0 1px 3px rgba(24, 117, 255, .4); }
.mode-seg button:disabled { opacity: .5; cursor: default; }
.composer-hint { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-size: 11px; color: #8b95a7; }
.send-button { border: 0; border-radius: 9px; padding: 7px 15px; background: #1875ff; color: #fff; font: inherit; font-size: 12.5px;
  font-weight: 500; cursor: pointer; margin-left: auto; }
.send-button:disabled { opacity: .4; cursor: default; }
.stop-button { background: #5a6479; }
@media (max-width: 900px) {
  .chat-content { padding: 4px 14px 16px; }
  .composer-slot, .wait-bar { margin-left: 14px; margin-right: 14px; }
}
.memory-status { display: flex; align-items: center; gap: 6px; color: #6b7280; font-size: 12px; padding: 0 12px; }
.memory-status::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.memory-status.done::before { background: #16a34a; }
</style>
