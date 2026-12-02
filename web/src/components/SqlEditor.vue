<template>
  <div ref="host" class="sql-editor-host" />
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { Compartment, EditorSelection, EditorState, RangeSet, StateEffect, StateField } from '@codemirror/state'
import { EditorView, GutterMarker, Decoration, drawSelection, gutter, keymap, lineNumbers } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { sql, MySQL, PostgreSQL, MSSQL, StandardSQL } from '@codemirror/lang-sql'
import { unifiedMergeView } from '@codemirror/merge'
import { barSpans, userEditedLines } from '@/utils/sqlReview.js'

const props = defineProps({
  modelValue: { type: String, default: '' },
  dialect: { type: String, default: 'mysql' },
  readOnly: Boolean,
  review: { type: Object, required: true }
})
const emit = defineEmits(['update:modelValue', 'selection', 'save'])

const host = ref(null)
const view = shallowRef(null)
const editability = new Compartment()
const reviewDetail = new Compartment()
let syncing = false

const setReviewMarks = StateEffect.define()
const reviewMarksField = StateField.define({
  create: () => RangeSet.empty,
  update(marks, tr) {
    let next = marks.map(tr.changes)
    for (const effect of tr.effects) if (effect.is(setReviewMarks)) next = effect.value
    return next
  }
})

class UserEditMark extends GutterMarker {}
const userEditMark = new UserEditMark()
const setUserMarks = StateEffect.define()
const userMarksField = StateField.define({
  create: () => RangeSet.empty,
  update(marks, tr) {
    const effect = tr.effects.find((item) => item.is(setUserMarks))
    return effect ? effect.value : marks.map(tr.changes)
  }
})

class ReviewBarMarker extends GutterMarker {
  constructor(kind, position, edited) {
    super(); this.kind = kind; this.position = position; this.edited = edited
  }
  eq(other) {
    return other.kind === this.kind && other.position === this.position && other.edited === this.edited
  }
  toDOM() {
    const wrap = document.createElement('div')
    wrap.className = 'cm-reviewBarWrap'
    if (this.kind) {
      const bar = document.createElement('div')
      bar.className = `cm-reviewBar ${this.kind} ${this.position || 'single'}`
      wrap.append(bar)
    }
    if (this.edited) {
      const bar = document.createElement('div')
      bar.className = 'cm-reviewBar user'
      wrap.append(bar)
    }
    return wrap
  }
}

const markAt = (state, field, pos) => {
  const marks = state.field(field, false)
  if (!marks || marks.isEmpty) return null
  let found = null
  marks.between(pos, pos, (from, to, value) => { found = value; return false })
  return found
}
const markerCache = new Map()
const combinedMarker = (kind, position, edited) => {
  const key = `${kind || ''}|${position || ''}|${edited ? 1 : 0}`
  if (!markerCache.has(key)) markerCache.set(key, new ReviewBarMarker(kind, position, edited))
  return markerCache.get(key)
}

const reviewGutter = gutter({
  class: 'cm-reviewGutter',
  lineMarker: (target, line) => {
    if (props.review.detailOpen) return null
    const model = markAt(target.state, reviewMarksField, line.from)
    const user = markAt(target.state, userMarksField, line.from)
    if (!model && !user) return null
    return combinedMarker(model?.kind || '', model?.position || '', Boolean(user))
  },
  lineMarkerChange: (update) =>
    update.startState.field(reviewMarksField, false) !== update.state.field(reviewMarksField, false) ||
    update.startState.field(userMarksField, false) !== update.state.field(userMarksField, false),
  initialSpacer: () => new ReviewBarMarker('insert', 'single', false)
})

const mergeExtensions = (original) => unifiedMergeView({
  original, mergeControls: false, gutter: true, highlightChanges: true,
  allowInlineDiffs: true, syntaxHighlightDeletions: true,
  collapseUnchanged: { margin: 3, minSize: 4 }
})

const reviewMarksFor = (state, decisions) => {
  const builder = []
  for (const span of barSpans(props.review.blocks, decisions)) {
    if (span.line > state.doc.lines) continue
    builder.push(new ReviewBarMarker(span.kind, span.pos).range(state.doc.line(span.line).from))
  }
  return RangeSet.of(builder, true)
}

const applyEditability = () => {
  view.value?.dispatch({ effects: editability.reconfigure([
    EditorState.readOnly.of(props.readOnly), EditorView.editable.of(!props.readOnly)
  ]) })
}
const applyReviewMarks = () => {
  const current = view.value
  if (!current) return
  const marks = !props.review.active || props.review.detailOpen
    ? RangeSet.empty : reviewMarksFor(current.state, props.review.decisions)
  current.dispatch({ effects: setReviewMarks.of(marks) })
}
const applyDetail = () => {
  const current = view.value
  if (!current) return
  const open = props.review.active && props.review.detailOpen
  current.dispatch({ effects: reviewDetail.reconfigure(open ? mergeExtensions(props.review.baseContent) : []) })
  applyReviewMarks()
}

// Purple bars: recomputed from (baseline vs current document) on every change; undoing an edit clears them.
const refreshUserMarks = () => {
  const current = view.value
  if (!current) return
  const text = current.state.doc.toString()
  const lines = props.review.baseline ? userEditedLines(props.review.baseline, text) : []
  const builder = []
  for (const line of lines) {
    if (line > current.state.doc.lines) continue
    builder.push(userEditMark.range(current.state.doc.line(line).from))
  }
  current.dispatch({ effects: setUserMarks.of(RangeSet.of(builder, true)) })
}
let userMarkTimer = null
const scheduleUserMarks = () => {
  clearTimeout(userMarkTimer)
  userMarkTimer = setTimeout(refreshUserMarks, 120)
}

const build = () => {
  const dialect = { mysql: MySQL, postgresql: PostgreSQL, mssql: MSSQL }[props.dialect] || StandardSQL
  view.value = new EditorView({
    parent: host.value,
    state: EditorState.create({
      doc: props.modelValue,
      extensions: [sql({ dialect }), drawSelection(), history(),
        reviewGutter, lineNumbers(),
        keymap.of([
          { key: 'Mod-s', run: () => { emit('save'); return true }, preventDefault: true },
          ...defaultKeymap, ...historyKeymap
        ]),
        editability.of([EditorState.readOnly.of(props.readOnly), EditorView.editable.of(!props.readOnly)]),
        reviewMarksField,
        userMarksField,
        reviewDetail.of([]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            emit('update:modelValue', update.state.doc.toString())
            if (!syncing) scheduleUserMarks()
          }
          if (update.selectionSet || update.docChanged) {
            const range = update.state.selection.main
            emit('selection', { start: range.from, end: range.to })
          }
        }),
        EditorView.theme({
          '&': { height: '100%', background: '#f4f5f9', color: '#1f2335', fontSize: '13px' },
          '.cm-scroller': { overflow: 'auto', fontFamily: '"Roboto Mono", monospace' },
          '.cm-content': { padding: '16px', lineHeight: '23px' },
          '.cm-gutters': { background: '#f4f5f9', border: 'none' },
          '.cm-lineNumbers .cm-gutterElement': { lineHeight: '23px', padding: '0 8px 0 4px', minWidth: '28px' },
          '.cm-reviewGutter': { width: '9px' },
          '.cm-reviewGutter .cm-gutterElement': { position: 'relative', padding: '0', lineHeight: '23px' },
          '&.cm-focused': { outline: 'none' }
        })]
    })
  })
}

watch(() => props.modelValue, (next) => {
  if (!view.value) return
  if (view.value.state.doc.toString() === next) return
  syncing = true
  view.value.dispatch({ changes: { from: 0, to: view.value.state.doc.length, insert: next } })
  syncing = false
})
watch(() => props.readOnly, applyEditability)
watch(() => [props.review.active, props.review.detailOpen, props.review.blocks, props.review.decisions], applyDetail, { deep: true })
watch(() => props.review.baseline, refreshUserMarks)

const jumpTo = (line) => {
  const current = view.value
  if (!current) return
  const target = Math.min(Math.max(line, 1), current.state.doc.lines)
  const pos = current.state.doc.line(target).from
  current.dispatch({ selection: { anchor: pos }, effects: EditorView.scrollIntoView(pos, { y: 'center' }) })
}

const replaceRange = (from, to, insert) => {
  view.value?.dispatch({ changes: { from, to, insert } })
}

const applySelection = (from, to) => {
  view.value?.dispatch({ selection: EditorSelection.range(from, to) })
}

const cursor = () => {
  const range = view.value?.state.selection.main
  return range ? { start: range.from, end: range.to } : { start: 0, end: 0 }
}

defineExpose({ jumpTo, replaceRange, applySelection, cursor, refreshUserMarks })

onMounted(() => {
  build()
  refreshUserMarks()
})
onBeforeUnmount(() => {
  clearTimeout(userMarkTimer)
  view.value?.destroy()
})
</script>

<style scoped>
.sql-editor-host { height: 100%; min-height: 0; }
.sql-editor-host :deep(.cm-editor) { height: 100%; }
</style>

<style>
/* Marker bar left of the line numbers: model changes (green/blue/red) beside user edits (purple) */
.cm-reviewBarWrap { position: absolute; left: 0; top: 0; bottom: 0; display: flex; gap: 2px; }
.cm-reviewBar { width: 3px; height: 100%; }
.cm-reviewBar.insert { background: #1a9e6a; }
.cm-reviewBar.update { background: #0d4ea8; }
.cm-reviewBar.delete { background: #c74e39; }
.cm-reviewBar.user { background: #8b5cf6; }
.cm-reviewBar.start { border-radius: 2px 2px 0 0; }
.cm-reviewBar.mid { border-radius: 0; }
.cm-reviewBar.end { border-radius: 0 0 2px 2px; }
.cm-reviewBar.single { border-radius: 2px; }
.cm-changedLine, .cm-insertedLine, .cm-inlineChangedLine { background: rgba(34, 197, 94, .12); }
.cm-changedText, .cm-insertedText { background: rgba(74, 222, 128, .38); border-radius: 2px; }
.cm-deletedLine { background: rgba(248, 113, 113, .16); text-decoration: line-through; text-decoration-color: rgba(185, 28, 28, .7); }
.cm-deletedText { background: rgba(248, 113, 113, .30); border-radius: 2px; text-decoration: line-through; }
.cm-changedLineGutter, .cm-inlineChangedLineGutter { background: rgba(34, 197, 94, .18); }
.cm-deletedLineGutter { background: rgba(248, 113, 113, .20); }
</style>
