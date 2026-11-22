// Coder 模型改动复核：把 (原版本, 模型提案) 的差异归纳成「代码块」，并给出块级决定的计算。
// 纯函数，便于单测。
//
// 分块规则（无阈值）：只有"连续变更"才算一个块 —— 相邻的删除/替换/新增同属一块。
// 配色规则（按行，不是按块）：新增行=绿、替换行=蓝；这样才能看出"哪几行是新加的"。
//
// 【行归属只用一份依据】所有"哪几行变了"的判断都来自**文档级行对齐**（行级 LCS），
// 不再用"字符偏移 → 行号"去猜：字符偏移在插入换行时落在**上一行行尾**，
// 但真正新出现的是**下一行**，靠偏移映射会把没改的行一起标上。
import { diff } from '@codemirror/merge'

// 每行的起始偏移，仅用于把块的字符区间映射到行（拒绝时要用字符区间）
const lineOffsets = (text) => {
  const offsets = [0]
  for (let index = 0; index < text.length; index += 1) {
    if (text.charCodeAt(index) === 10) offsets.push(index + 1)
  }
  return offsets
}

/** 位置 → 0 起的行下标 */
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
 * 手改侧的行比较键：忽略首尾空白。
 *
 * 编辑器在行首缩进里按回车时（CodeMirror 的智能缩进）会**把这一行原有的缩进吃掉、
 * 按新缩进重写**，于是"下面那行"的缩进被改了 —— 那不是用户改的内容，
 * 不该被标成「你的修改」。所以判断手改只比较内容，忽略纯缩进差异；
 * 行内部的空白仍然算改动（`SELECT a,b` → `SELECT a, b` 要标出来）。
 */
const contentKey = (line) => String(line ?? '').trim()

/** 原文比较键（模型侧）：文本确实变了就算变了，缩进改动也要如实标注 */
const exactKey = (line) => line

/**
 * 行级 LCS 对齐 + 「整段删除 ↦ 整段新增」逐行配对成替换。
 * @returns {string[]} 与 `propLines` 等长：'same' | 'insert' | 'update'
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
  // 与基准一字不差的行必须显式标成 same：默认值是 insert，
  // 否则块内"没变的那几行"会被当成新增行一起涂色。
  for (const entry of walk) if (entry[0] === 'same') kinds[entry[2]] = 'same'
  // 「整段删除 + 整段新增」逐行配对成替换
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
 * 大文档的线性兜底（避免 O(n·m)）：去掉公共前缀 / 后缀行，中间部分按变更处理。
 * 只在行数乘积过大时使用；改动通常都是局部的，效果足够。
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

/** 文档级行对齐：新文本每一行的类型（same / insert / update）；模型侧与手改侧共用 */
const alignLineKinds = (baseText, newText, keyOf) => {
  const baseKeys = String(baseText ?? '').split('\n').map(keyOf)
  const propKeys = String(newText ?? '').split('\n').map(keyOf)
  return baseKeys.length * propKeys.length > 400000
    ? linearLineKinds(baseKeys, propKeys)
    : matchLines(baseKeys, propKeys)
}

/**
 * 把两段文本的差异归纳成代码块。
 *
 * `@codemirror/merge` 的 `diff()` 给出**字符级**变更（块的 fromA/toA/fromB/toB，
 * 「拒绝」按它做定向替换），但**行区间与逐行类型取自文档级行对齐**：
 * 先取该变更覆盖到的行作为候选窗口，再向两侧扩展到连续有变化的行，
 * 最后去掉两端与基准相同的行。这样"插入一个空行"只会落在那个空行上，
 * 不会连累上一行 / 下一行（用户反馈过的错标）。
 *
 * @returns {Array<{id,index,fromA,toA,fromB,toB,origFrom,origTo,kind,lineKinds,
 *                  startLine,endLine,deletedLines,addedLines}>}
 *   kind: 'insert' | 'update' | 'delete'（块的总体类型，用于块头文案）
 *   lineKinds[i]: 块内第 i 行（startLine+i）的类型（insert/update/delete/same）
 *   origFrom/origTo: **提案文档原始坐标**，永不被重映射，用于计算「模型基线」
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
      // 纯删除：提案侧没有对应行，锚在删除位置所在行
      const anchor = lineIndexAt(offsets, fromB)
      return { fromA, toA, fromB, toB, start: anchor, end: anchor }
    }
    const candidates = new Set([lineIndexAt(offsets, fromB), lineIndexAt(offsets, Math.max(fromB, toB - 1))])
    // 起点落在 [fromB, toB] 的行 = 由这次插入新产生的行
    for (let index = 0; index < offsets.length; index += 1) {
      if (offsets[index] >= fromB && offsets[index] <= toB) candidates.add(index)
    }
    let start = Math.min(...candidates)
    let end = Math.max(...candidates)
    // 连续有变化的行同属一块（无阈值分块）
    while (start > 0 && kinds[start - 1] !== 'same') start -= 1
    while (end + 1 < kinds.length && kinds[end + 1] !== 'same') end += 1
    // 两端与基准相同的行不属于这次改动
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
      // 行数要按**合并后**的区间算：字符级片段的行数相加没有意义
      deletedLines: lineCount(base.slice(block.fromA, block.toA)),
      addedLines: lineCount(next.slice(block.fromB, block.toB))
    }
  })
}

/** 按块区间取文档级逐行类型（供调用方/单测单独使用） */
export const blockLineKinds = (baseText = '', newText = '', block) => {
  const expected = block.endLine - block.startLine + 1
  if (block.fromB === block.toB) return new Array(expected).fill('delete')
  const kinds = alignLineKinds(baseText, newText, exactKey)
  const slice = kinds.slice(block.startLine - 1, block.endLine)
  while (slice.length < expected) slice.push('same')
  return slice
}

/**
 * 常驻态标记条：逐行出条，颜色取**该行**的类型（新增绿 / 替换蓝）；纯删除块不显示。
 * pos 决定块内首/中/末行的圆角，用来把相邻行连成一条。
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
 * 「模型基线」：提案内容，但把**已拒绝**的块换成改动前的原文。
 * 这是判断"哪些行是用户自己改的"的比较基准 —— 拒绝造成的回退不算用户改动。
 * 按原始坐标**降序**替换，避免前一次替换影响后一次的偏移。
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
 * 用户手改涉及的行 = 当前文档与「模型基线」的**内容**差异。
 *
 * 两条规则（都是按用户反馈定的）：
 * 1. 比较**行内容**而不是字符偏移 —— 插入换行时字符偏移落在上一行行尾，
 *    按偏移映射会把上一行/下一行一起标上，用户看到的就是"没改的行也被标记了"。
 * 2. 忽略首尾空白 —— 编辑器智能缩进会顺手改掉相邻行的缩进，那不是用户改的内容。
 *
 * 因为是每次按内容重算，**把手改撤掉（或改回原样）后差异消失，紫条也随之消失**。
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
 * 「拒绝」要做的定向替换。
 *
 * 现在**只有拒绝才改文本**：接受 = 保留编辑器里的当前内容（可能含用户手改），
 * 所以不再整体重建文档，用户的手动编辑不会被模型提案文本覆盖。
 *
 * @returns {Array<{from:number,to:number,insert:string}>} 按 from 升序、互不重叠
 */
export const rejectSpecs = (blocks = [], decisions = {}) => blocks
  .filter((block) => decisions[block.id] === 'reject')
  .map((block) => ({
    from: Math.min(block.fromB, block.toB),
    to: Math.max(block.fromB, block.toB),
    insert: String(block.baseText ?? '')
  }))
  .sort((left, right) => left.from - right.from)

/** 块头文案的数据：第 x–y 行 · 类型 */
export const blockRange = (block) => (block.startLine === block.endLine
  ? `${block.startLine}` : `${block.startLine}–${block.endLine}`)
