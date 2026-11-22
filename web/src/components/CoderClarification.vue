<template>
  <section v-if="active" class="clarify-card" role="dialog" :aria-label="$t('coder_clarify_title')">
    <header class="cc-head">
      <p class="cc-q">
        {{ current.title }}
        <em v-if="current.description">{{ current.description }}</em>
      </p>
      <span class="cc-nav">
        <template v-if="questions.length > 1">
          <button type="button" :disabled="index === 0" :aria-label="$t('coder_clarify_prev')" @click="go(-1)">‹</button>
          <span class="count">{{ index + 1 }}/{{ questions.length }}</span>
          <button type="button" :disabled="index === questions.length - 1" :aria-label="$t('coder_clarify_next')" @click="go(1)">›</button>
        </template>
        <button type="button" class="close" :aria-label="$t('coder_clarify_cancel')" :title="$t('coder_clarify_cancel')" @click="emit('cancel')">×</button>
      </span>
    </header>

    <p v-if="error" role="alert" class="cc-error">{{ error }}</p>

    <div class="cc-opts" role="radiogroup" :aria-label="current.title">
      <button v-for="(option, position) in current.options" :key="option.id" type="button" role="radio"
        :aria-checked="draft.selected === option.id" class="cc-opt" :class="{ sel: draft.selected === option.id }"
        @click="pick(option.id)">
        <span class="no">{{ position + 1 }}</span>
        <span class="label">{{ option.label
          }}<span v-if="option.recommended || current.recommended_option_id === option.id" class="tag">{{ $t('coder_clarify_recommended') }}</span></span>
        <span class="go">{{ draft.selected === option.id ? '✓' : '→' }}</span>
      </button>
      <button type="button" role="radio" :aria-checked="manual" class="cc-opt other" :class="{ sel: manual }" @click="pickManual">
        <span class="no">✎</span>
        <span class="label">{{ $t('coder_clarify_other') }}</span>
      </button>
      <textarea v-if="manual" ref="manualRef" v-model="draft.text"
        :aria-label="$t('coder_clarify_manual_aria', { question: current.title })"
        :placeholder="$t('coder_clarify_manual_placeholder')" maxlength="1000" rows="3" />
    </div>

    <footer class="cc-foot">
      <button type="button" class="primary" :disabled="!reply || busy" :title="reply ? '' : $t('coder_clarify_incomplete')" @click="submit">
        {{ $t('coder_clarify_submit') }}
      </button>
    </footer>
  </section>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { buildClarificationReply, clarificationDrafts, clarificationQuestions, manualChoice } from '@/utils/clarification.js'

const { t } = useI18n()
const props = defineProps({
  checkpoint: { type: Object, default: null }, busy: Boolean, error: { type: String, default: '' }
})
const emit = defineEmits(['submit', 'cancel'])
const questions = ref([])
const drafts = reactive({})
const index = ref(0)
const manualRef = ref(null)
let hookId = ''

const active = computed(() => props.checkpoint?.hook_type === 'coder_clarification' && questions.value.length > 0)
const current = computed(() => questions.value[index.value] || { id: '', title: '', options: [] })
const draft = computed(() => drafts[current.value.id] || { selected: '', text: '' })
const manual = computed(() => draft.value.selected === manualChoice)
const reply = computed(() => (active.value ? buildClarificationReply(props.checkpoint, questions.value, drafts, {
  header: t('coder_clarify_supplement_header'), answer: t('coder_clarify_answer_label')
}) : null))

watch(() => props.checkpoint?.hook_id, () => {
  const checkpoint = props.checkpoint
  if (checkpoint?.hook_type !== 'coder_clarification' || checkpoint.hook_id === hookId) return
  hookId = checkpoint.hook_id
  questions.value = clarificationQuestions(checkpoint.questions)
  Object.keys(drafts).forEach((key) => { delete drafts[key] })
  Object.assign(drafts, clarificationDrafts(questions.value, checkpoint.answers))
  index.value = 0
}, { immediate: true })

const go = (step) => { index.value = Math.min(questions.value.length - 1, Math.max(0, index.value + step)) }
const answered = (question) => {
  const value = drafts[question.id]
  if (!value || !value.selected) return false
  return value.selected !== manualChoice || !!String(value.text || '').trim()
}
const pick = (optionId) => {
  drafts[current.value.id].selected = optionId
  const next = questions.value.findIndex((question, position) => position > index.value && !answered(question))
  if (next > -1) index.value = next
}
const pickManual = async () => {
  drafts[current.value.id].selected = manualChoice
  await nextTick()
  manualRef.value?.focus()
}
const submit = () => { if (reply.value && !props.busy) emit('submit', reply.value) }
</script>

<style scoped>
.clarify-card { display: flex; flex-direction: column; max-height: 56vh; border: 1px solid #d7e0f0; border-radius: 14px;
  background: #fff; box-shadow: 0 6px 18px rgb(24 43 90 / 8%); overflow: hidden; }
.cc-head { flex: none; display: flex; align-items: flex-start; gap: 10px; padding: 14px 16px 10px; }
.cc-q { flex: 1; min-width: 0; margin: 0; font-size: 13.5px; font-weight: 600; line-height: 1.7; overflow-wrap: anywhere; }
.cc-q em { display: block; margin-top: 4px; font-style: normal; font-weight: 400; color: #6b7688; font-size: 12px; }
.cc-nav { flex: none; display: flex; align-items: center; gap: 2px; color: #6b7688; font-size: 12px; }
.cc-nav button { border: 0; background: transparent; color: #8b95a7; padding: 2px 5px; border-radius: 6px;
  font: inherit; font-size: 15px; line-height: 1; cursor: pointer; }
.cc-nav button:hover:not(:disabled) { background: #f2f5fa; color: #333c4e; }
.cc-nav button:disabled { opacity: .4; cursor: default; }
.cc-nav .count { padding: 0 4px; font-variant-numeric: tabular-nums; }
.cc-nav .close { font-size: 17px; margin-left: 4px; }
.cc-error { flex: none; margin: 0 16px 8px; padding: 8px 10px; border-radius: 8px; background: #fff4f4; color: #c54444; font-size: 12px; }
.cc-opts { flex: 1; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: 6px; padding: 0 14px; }
.cc-opt { display: flex; align-items: center; gap: 10px; width: 100%; text-align: left; padding: 10px 12px;
  border: 1px solid transparent; border-radius: 10px; background: #f7f8fa; color: inherit;
  font: inherit; font-size: 12.5px; cursor: pointer; overflow-wrap: anywhere; }
.cc-opt:hover { border-color: #c9d8f5; background: #f2f6ff; }
.cc-opt.sel { border-color: #bcd2f7; background: #e8f0ff; }
.cc-opt .no { flex: none; display: flex; align-items: center; justify-content: center; width: 20px; height: 20px;
  border-radius: 50%; background: #e8ecf4; color: #40506b; font-size: 11.5px; font-weight: 600; }
.cc-opt.sel .no { background: #1875ff; color: #fff; }
.cc-opt .label { flex: 1; min-width: 0; }
.cc-opt .tag { margin-left: 6px; padding: 1px 6px; border-radius: 5px; background: #eef3fb; color: #6483b0; font-size: 10.5px; }
.cc-opt .go { flex: none; color: #8b95a7; }
.cc-opt.sel .go { color: #0d4ea8; }
.cc-opt.other { border-style: dashed; border-color: #dbe2ee; background: #fff; color: #6b7688; }
.cc-opt.other:hover { border-color: #c9d8f5; }
.cc-opt.other.sel { border-style: solid; border-color: #bcd2f7; background: #f8fbff; color: #0d4ea8; }
.cc-opts textarea { flex: none; box-sizing: border-box; width: 100%; padding: 9px 11px; border: 1px solid #dce4f1;
  border-radius: 10px; font: inherit; font-size: 12.5px; min-height: 62px; max-height: 130px; resize: vertical; }
.cc-opts textarea:focus { outline: 1px solid #92b7f9; }
.cc-foot { flex: none; display: flex; justify-content: flex-end; padding: 11px 14px 13px; }
.cc-foot .primary { border: 0; border-radius: 8px; padding: 7px 14px; background: #1875ff; color: #fff;
  font: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer; }
.cc-foot .primary:disabled { opacity: .4; cursor: default; }
</style>
