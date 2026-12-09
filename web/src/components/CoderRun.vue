<template>
  <div class="run">
    <article v-if="user" class="msg-user">
      <div class="bubble">{{ user.content }}</div>
    </article>

    <button v-if="steps.length || live" type="button" class="run-head" @click="toggle">
      <svg class="caret" :class="{ folded: !opened }" viewBox="0 0 16 16" fill="none">
        <path d="M4 6l4 4 4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
      <span class="label">{{ $t('coder_chat_thoughts') }}</span>
      <span class="count">{{ $t('coder_chat_steps', { n: steps.length }) }}{{ live ? ` · ${$t('coder_chat_in_progress')}` : '' }}</span>
      <span class="grow" />
      <span class="badge" :class="status.tone">{{ status.text }}</span>
    </button>

    <div v-if="opened && steps.length" class="steps">
      <div v-for="(step, index) in steps" :key="step.message_id || `tool-${index}`"
        class="step" :class="[step.kind, { now: live && index === steps.length - 1 }]">
        <span class="dot" />
        <template v-if="step.kind === 'tool'">
          <span class="tag">{{ $t('coder_chat_step_tool') }}</span>
          <span class="k">{{ stepLabel(step) }}</span>
        </template>
        <template v-else-if="step.kind === 'reasoning'">
          <button class="reasoning-head" type="button" :aria-expanded="step.opened !== false" @click="toggleReasoning(step)">
            <span class="tag">{{ $t('coder_step_reasoning') }}</span>
            <span class="meta">{{ $t('coder_chat_thinking_chars', { n: (step.text || '').length }) }}</span>
            <span class="mini" :class="{ folded: step.opened === false }" />
          </button>
          <pre v-if="step.opened !== false" class="reasoning-body">{{ step.text }}</pre>
        </template>
        <template v-else>{{ step.text }}</template>
      </div>
    </div>

    <article v-for="message in visibleMessages" :key="message.message_id" class="result markdown-body" v-html="message.html">
    </article>
    <article v-if="live && draft" class="result markdown-body draft" v-html="draftHtml" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { renderMarkdown, renderMessage } from '@/utils/markdown.js'

const { t, te } = useI18n()

const props = defineProps({
  user: { type: Object, default: null },
  messages: { type: Array, default: () => [] },
  steps: { type: Array, default: () => [] },
  live: Boolean,
  waiting: { type: String, default: '' },
  draft: { type: String, default: '' }
})

const opened = ref(props.live)
watch(() => props.live, (value) => { if (value) opened.value = true })
const toggle = () => { opened.value = !opened.value }
const toggleReasoning = (step) => { step.opened = step.opened !== true }

const visibleMessages = computed(() => props.messages
  .filter((message) => !message.temporary)
  .map((message) => ({ message_id: message.message_id, html: renderMessage(message.content, message.artifact) }))
  .filter((message) => message.html))
const draftHtml = computed(() => renderMarkdown(props.draft))

const status = computed(() => {
  if (props.live) return { tone: 'active', text: t('coder_status_active') }
  if (props.waiting === 'review') return { tone: 'wait', text: t('coder_status_waiting_review') }
  if (props.waiting === 'clarification') return { tone: 'wait', text: t('coder_status_waiting_clarification') }
  return { tone: 'done', text: t('coder_status_done') }
})
const stepLabel = (step) => {
  const key = step.tool_name ? `coder_tool_${step.tool_name}` : ''
  return key && te(key) ? t(key) : (step.text || '')
}
</script>

<style scoped>
.msg-user { display: flex; justify-content: flex-end; margin: 16px 0 18px; }
.msg-user .bubble { max-width: 82%; background: #f1f3f7; border-radius: 12px 12px 4px 12px; padding: 10px 14px; white-space: pre-wrap; color: #2b3446; overflow-wrap: anywhere; }
.run { margin: 0 0 22px; }
.run-head { display: flex; align-items: center; gap: 8px; width: 100%; padding: 4px 0; border: 0; background: transparent;
  font: inherit; text-align: left; cursor: pointer; color: #828b9c; }
.run-head:hover { color: #5a6479; }
.caret { width: 13px; height: 13px; flex: none; transition: transform .18s ease; }
.caret.folded { transform: rotate(-90deg); }
.run-head .label { font-size: 12.5px; }
.run-head:hover .label { color: #242b3c; }
.run-head .count { font-size: 11.5px; color: #a2aab8; }
.run-head .grow { flex: 1; }
.badge { font-size: 11px; padding: 2px 9px; border-radius: 20px; white-space: nowrap; }
.badge.done { background: #eaf7f1; color: #1a9e6a; }
.badge.active { background: #eef4ff; color: #0d4ea8; }
.badge.wait { background: #fbf4e6; color: #b8770f; }
.reasoning-head { display: inline-flex; align-items: baseline; gap: 6px; padding: 0; border: 0;
  background: transparent; font: inherit; color: #6b7688; cursor: pointer; }
.reasoning-head:hover { color: #4a5468; }
.reasoning-head .meta { font-size: 11px; color: #a2aab8; }
.reasoning-head .mini { width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent;
  border-top: 5px solid #a2aab8; transform: translateY(-1px); transition: transform .15s ease; }
.reasoning-head .mini.folded { transform: rotate(-90deg); }
.reasoning-body { margin: 4px 0 6px; padding: 8px 11px; max-height: 260px; overflow: auto; white-space: pre-wrap;
  background: #f7f8fa; border-radius: 8px; color: #5a6479; font-size: 12px; line-height: 1.7; font-family: inherit; }
.steps { position: relative; padding: 6px 0 4px 26px; }
.steps::before { content: ""; position: absolute; left: 13px; top: 14px; bottom: 14px; width: 1px; background: #e6e9f0; }
.step { position: relative; padding: 4px 0; font-size: 12.5px; line-height: 1.7; color: #6b7688; overflow-wrap: anywhere; }
.step .dot { position: absolute; left: -16px; top: 9px; width: 6px; height: 6px; border-radius: 50%; background: #d5dae3; }
.step.tool { color: #4a5468; }
.step.tool .dot { background: #1875ff; }
.step.now .dot { background: #1875ff; animation: pulse 1.1s ease-in-out infinite; }
.step .k { color: #242b3c; font-weight: 500; }
.step .tag { font-size: 11px; color: #1875ff; margin-right: 4px; }
.result { padding: 10px 0 0 26px; font-size: 13px; line-height: 1.75; color: #333c4e; overflow-wrap: anywhere; }
.result + .result { padding-top: 8px; }
.result :deep(p) { margin: 0 0 8px; }
.result :deep(ul), .result :deep(ol) { margin: 0 0 8px; padding-left: 17px; }
.result :deep(li) { margin-bottom: 4px; }
.result :deep(h1), .result :deep(h2) { margin: 18px 0 8px; font-size: 18px; font-weight: 700; color: #141b2b; border-bottom: 0; padding-bottom: 0; }
.result :deep(h3) { margin: 15px 0 6px; font-size: 15px; font-weight: 700; color: #1a2233; }
.result :deep(h4), .result :deep(h5), .result :deep(h6) { margin: 12px 0 5px; font-size: 13.5px; font-weight: 600; color: #202939; }
.result :deep(strong) { font-weight: 700; color: #141b2b; }
.result :deep(em) { color: #202939; }
.result :deep(code) { background: #f7f8fa; border-radius: 4px; padding: 1px 5px; font-size: 11.5px; font-family: "Roboto Mono", monospace; color: #3d4560; }
.result :deep(blockquote) { margin: 0 0 8px; padding: 9px 12px; background: #f7f8fa; border-radius: 8px; color: #5a6479; }
.result :deep(table) { border-collapse: collapse; margin: 0 0 8px; font-size: 12px; }
.result :deep(th), .result :deep(td) { padding: 5px 10px; text-align: left; }
.result :deep(th) { color: #333c4e; font-weight: 600; }
.result :deep(img) { max-width: 100%; }
.result :deep(.code) { margin: 4px 0 0; background: #f7f8fa; border-radius: 10px; overflow: hidden; }
.result :deep(.code-top) { display: flex; align-items: center; gap: 8px; padding: 10px 13px 0; font-size: 11.5px; color: #8b96a7; }
.result :deep(.code-top b) { color: #5a6479; font-weight: 600; }
.result :deep(.code pre) { margin: 0; padding: 8px 13px 13px; overflow: auto; max-height: 320px; background: transparent; }
.result :deep(.code pre code) { background: transparent; padding: 0; font-size: 12px; line-height: 1.7; color: #1f2335; }
.draft { color: #333c4e; }
.draft :deep(:last-child) { margin-bottom: 0; }
@keyframes pulse { 50% { opacity: .3; } }
</style>
