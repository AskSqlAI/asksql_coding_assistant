// Coder change review: group the diff of (committed version, model proposal) into blocks and
// compute per-block decisions. Pure functions, which keeps them unit-testable.
//
// Block rule (no threshold): only contiguous changes form a block; adjacent delete/replace/insert stay together.
// Colour rule (per line, not per block): inserted = green, updated = blue; that is what shows which lines are new.
//
// [One source of truth for line ownership] Every "which lines changed" decision comes from the
// document-level line alignment (line-level LCS), never from guessing "character offset -> line number":
// an offset lands at the end of the previous line when a newline is inserted, while the line that
import { diff } from '@codemirror/merge'

// Start offset of each line; used only to map a block's character range to lines.
const lineOffsets = (text) => {
  const offsets = [0]
  for (let index = 0; index < text.length; index += 1) {
    if (text.charCodeAt(index) === 10) offsets.push(index + 1)
  }
  return offsets
}

/** Position -> zero-based line index */
const lineIndexAt = (offsets, pos) => {
  let low = 0
  let high = offsets.length - 1
  while (low < high) {
    const mid = (low + high + 1) >> 1
    if (offsets[mid] <= pos) low = mid
    else high = mid - 1
  }
  return low
}

const lineCount = (text) => (text ? text.replace(/\n$/, '').split('\n').length : 0)

/**
 * Comparison key for user edits: ignore leading and trailing whitespace.
 *
 * When Enter is pressed inside a line's indentation, CodeMirror's smart indent rewrites
 * that indentation, so the following line's indent can change without the user editing it.
 * That is not a user edit and must not be marked as one; compare content only and ignore
 * pure indentation differences. Whitespace inside a line still counts (SELECT a,b -> SELECT a, b).
 */
const contentKey = (line) => String(line ?? '').trim()

/** Raw comparison key (model side): any textual change counts, indentation included */
const exactKey = (line) => line

/**
 * Line-level LCS alignment, with "whole block deleted -> whole block inserted" paired into updates.
 * @returns {string[]} same length as propLines: 'same' | 'insert' | 'update'
 */
const matchLines = (baseLines, propLines) => {
  const rows = baseLines.length
  const cols = propLines.length
  const table = Array.from({ length: rows + 1 }, () => new Array(cols + 1).fill(0))
  for (let i = rows - 1; i >= 0; i -= 1) {
    for (let j = cols - 1; j >= 0; j -= 1) {
      table[i][j] = baseLines[i] === propLines[j]
        ? table[i + 1][j + 1] + 1
        : Math.max(table[i + 1][j], table[i][j + 1])
    }
  }
  const kinds = new Array(cols).fill('insert')
  const walk = []
  let i = 0
  let j = 0
  while (i < rows && j < cols) {
    if (baseLines[i] === propLines[j]) { walk.push(['same', i, j]); i += 1; j += 1 }
    else if (table[i + 1][j] >= table[i][j + 1]) { walk.push(['base', i, -1]); i += 1 }
    else { walk.push(['prop', -1, j]); j += 1 }
  }
  while (i < rows) { walk.push(['base', i, -1]); i += 1 }
  while (j < cols) { walk.push(['prop', -1, j]); j += 1 }
  // Lines identical to the baseline must be marked same explicitly: the default is insert,
  // otherwise unchanged lines inside a block would be painted as additions.
  for (const entry of walk) if (entry[0] === 'same') kinds[entry[2]] = 'same'
  // Pair "whole block deleted + whole block inserted" line by line into updates
  let index = 0
  while (index < walk.length) {
    if (walk[index][0] !== 'base') { index += 1; continue }
    const removed = []
    while (index < walk.length && walk[index][0] === 'base') { removed.push(walk[index][1]); index += 1 }
    const added = []
    while (index < walk.length && walk[index][0] === 'prop') { added.push(walk[index][2]); index += 1 }
    for (let k = 0; k < Math.min(removed.length, added.length); k += 1) kinds[added[k]] = 'update'
  }
  return kinds
}

/**
 * Linear fallback for large documents (avoids O(n*m)): strip the common prefix/suffix lines and treat the middle as changed.
 * Used only when the product of line counts is large; edits are usually local, so this is enough.
 */
const linearLineKinds = (baseKeys, propKeys) => {
  let head = 0
  while (head < baseKeys.length && head < propKeys.length && baseKeys[head] === propKeys[head]) head += 1
  let baseTail = baseKeys.length - 1
  let propTail = propKeys.length - 1
  while (baseTail >= head && propTail >= head && baseKeys[baseTail] === propKeys[propTail]) {
    baseTail -= 1
    propTail -= 1
  }
  const removed = baseTail - head + 1
  const kinds = new Array(propKeys.length).fill('same')
  for (let index = head; index <= propTail; index += 1) kinds[index] = removed > 0 ? 'update' : 'insert'
  return kinds
}

/** Document-level alignment: type of every line in the new text (same / insert / update), shared by both sides */
const alignLineKinds = (baseText, newText, keyOf) => {
  const baseKeys = String(baseText ?? '').split('\n').map(keyOf)
  const propKeys = String(newText ?? '').split('\n').map(keyOf)
  return baseKeys.length * propKeys.length > 400000
    ? linearLineKinds(baseKeys, propKeys)
    : matchLines(baseKeys, propKeys)
}

/**
 * Group the difference between two texts into blocks.
 *
 * @codemirror/merge diff() reports character-level changes (fromA/toA/fromB/toB per change,
 * used for targeted replacement on rejection), while line ranges and per-line types come from
 * the document-level alignment: take the lines the change covers as a candidate window, extend
 * it to contiguous changed lines, then drop unchanged lines at both ends. Inserting one blank
 * line therefore marks that line only, not its neighbours (a mis-mark reported by users).
 *
 * @returns {Array<{id,index,fromA,toA,fromB,toB,origFrom,origTo,kind,lineKinds,
 *                  startLine,endLine,deletedLines,addedLines}>}
 *   kind: 'insert' | 'update' | 'delete' (overall block type, used in the block header)
 *   lineKinds[i]: type of line i in the block (startLine+i): insert/update/delete/same
 *   origFrom/origTo: original coordinates in the proposal, never remapped, used for the model baseline
 */
export const reviewBlocks = (baseText = '', newText = '') => {
  const base = String(baseText ?? '')
  const next = String(newText ?? '')
  if (base === next) return []
  const kinds = alignLineKinds(base, next, exactKey)
  const offsets = lineOffsets(next)
  const raw = diff(base, next).map((change) => {
    const fromA = Math.min(change.fromA, base.length)
    const toA = Math.min(change.toA, base.length)
    const fromB = Math.min(change.fromB, next.length)
    const toB = Math.min(change.toB, next.length)
    if (fromB === toB) {
      // Pure deletion: the proposal has no matching line, anchor at the line holding the deletion
      const anchor = lineIndexAt(offsets, fromB)
      return { fromA, toA, fromB, toB, start: anchor, end: anchor }
    }
    const candidates = new Set([lineIndexAt(offsets, fromB), lineIndexAt(offsets, Math.max(fromB, toB - 1))])
    // Lines whose start falls in [fromB, toB] are the lines created by this insertion
    for (let index = 0; index < offsets.length; index += 1) {
      if (offsets[index] >= fromB && offsets[index] <= toB) candidates.add(index)
    }
    let start = Math.min(...candidates)
    let end = Math.max(...candidates)
    // Contiguous changed lines form one block (no threshold)
    while (start > 0 && kinds[start - 1] !== 'same') start -= 1
    while (end + 1 < kinds.length && kinds[end + 1] !== 'same') end += 1
    // Lines identical to the baseline at both ends are not part of this change
    while (start < end && kinds[start] === 'same') start += 1
    while (end > start && kinds[end] === 'same') end -= 1
    return { fromA, toA, fromB, toB, start, end }
  })
  const merged = []
  for (const item of raw) {
    const last = merged[merged.length - 1]
    if (last && item.start <= last.end + 1) {
      last.toA = item.toA
      last.toB = item.toB
      last.end = Math.max(last.end, item.end)
      continue
    }
    merged.push({ ...item })
  }
  return merged.map((block, index) => {
    const expected = block.end - block.start + 1
    let lineKinds = kinds.slice(block.start, block.end + 1)
    if (block.fromB === block.toB) lineKinds = new Array(expected).fill('delete')
    const usable = lineKinds.filter((kind) => kind !== 'same')
    const kind = usable.length && usable.every((value) => value === 'delete') ? 'delete'
      : usable.length && usable.every((value) => value === 'insert') ? 'insert' : 'update'
    return {
      id: `b${index + 1}`, index: index + 1,
      fromA: block.fromA, toA: block.toA, fromB: block.fromB, toB: block.toB,
      origFrom: block.fromB, origTo: block.toB,
      kind, lineKinds,
      startLine: block.start + 1, endLine: block.end + 1,
      // Count lines over the merged range; summing the line counts of character fragments is meaningless
      deletedLines: lineCount(base.slice(block.fromA, block.toA)),
      addedLines: lineCount(next.slice(block.fromB, block.toB))
    }
  })
}

/** Document-level per-line types over a block range (also for callers and unit tests) */
export const blockLineKinds = (baseText = '', newText = '', block) => {
  const expected = block.endLine - block.startLine + 1
  if (block.fromB === block.toB) return new Array(expected).fill('delete')
  const kinds = alignLineKinds(baseText, newText, exactKey)
  const slice = kinds.slice(block.startLine - 1, block.endLine)
  while (slice.length < expected) slice.push('same')
  return slice
}

/**
 * Persistent marker bars: one bar per line, coloured by that line's type (insert green / update blue); pure deletions draw none.
 * pos decides the corner radius of the first/middle/last bar so adjacent lines join into one strip.
 */
export const barSpans = (blocks, decisions = {}) => {
  const spans = []
  for (const block of blocks) {
    if (decisions[block.id] !== undefined) continue
    if (block.kind === 'delete') continue
    for (let line = block.startLine; line <= block.endLine; line += 1) {
      const kind = block.lineKinds?.[line - block.startLine] || block.kind
      if (kind !== 'insert' && kind !== 'update') continue
      const pos = block.startLine === block.endLine ? 'single'
        : line === block.startLine ? 'start' : line === block.endLine ? 'end' : 'mid'
      spans.push({ line, kind, pos })
    }
  }
  return spans
}

/**
 * "Model baseline": the proposal content with rejected blocks replaced by their pre-change text.
 * This is the reference for deciding which lines the user edited; reverted rejections are not edits.
 * Replace in descending original coordinates so one replacement cannot shift the next.
 */
export const baselineText = (proposalText = '', blocks = [], decisions = {}) => {
  let text = String(proposalText ?? '')
  for (const block of [...blocks].sort((left, right) => right.origFrom - left.origFrom)) {
    if (decisions[block.id] !== 'reject') continue
    const from = Math.min(block.origFrom, block.origTo)
    const to = Math.max(block.origFrom, block.origTo)
    text = text.slice(0, from) + String(block.baseText ?? '') + text.slice(to)
  }
  return text
}

/**
 * Lines touched by the user = content difference between the current document and the model baseline.
 *
 * Two rules, both from user feedback:
 * 1. Compare line content, not character offsets: when a newline is inserted the offset lands at
 *    the end of the previous line, so offset mapping also marks the neighbouring line; users saw
 *    unchanged lines marked. 2. Ignore leading and trailing whitespace: smart indent adjusts
 *
 *    neighbouring indentation, which is not a user edit. Since this is recomputed from content,
 */
export const userEditedLines = (baseline = '', current = '') => {
  const base = String(baseline ?? '')
  const now = String(current ?? '')
  if (base === now) return []
  const kinds = alignLineKinds(base, now, contentKey)
  const lines = []
  kinds.forEach((kind, index) => { if (kind !== 'same') lines.push(index + 1) })
  return lines
}

export const countPending = (blocks, decisions = {}) =>
  blocks.filter((block) => decisions[block.id] === undefined).length

export const countAccepted = (blocks, decisions = {}) =>
  blocks.filter((block) => decisions[block.id] === 'accept').length

/**
 * Targeted replacements performed by "reject".
 *
 * Only rejection changes text now: accept keeps whatever the editor holds (including user edits),
 * so the document is never rebuilt and user edits cannot be overwritten by the proposal.
 *
 * @returns {Array<{from:number,to:number,insert:string}>} ascending by from, non-overlapping
 */
export const rejectSpecs = (blocks = [], decisions = {}) => blocks
  .filter((block) => decisions[block.id] === 'reject')
  .map((block) => ({
    from: Math.min(block.fromB, block.toB),
    to: Math.max(block.fromB, block.toB),
    insert: String(block.baseText ?? '')
  }))
  .sort((left, right) => left.from - right.from)

/** Data for the block header: lines x-y, type */
export const blockRange = (block) => (block.startLine === block.endLine
  ? `${block.startLine}` : `${block.startLine}–${block.endLine}`)
