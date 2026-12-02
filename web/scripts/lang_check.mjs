// English-output check: run the first three questions of s2_shopping_us.py in normal and plan mode,
// counting CJK characters in assistant text excluding SQL fences and inline code.
// CJK inside SQL is not counted: the database itself stores Chinese text.
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'

const TEST_FILE = 'C:/Users/dell/PycharmProjects/asksql_20250910/asksql_tasks/test/s2_shopping_us.py'
const API = 'http://127.0.0.1:8777/ask/sql_coder'
const OUT = 'C:/Users/dell/PycharmProjects/sql-coder-cli/reports/lang_check'
const TAKEN = Number(process.env.LANG_CHECK_TAKEN || 3)
const RUN_TIMEOUT_MS = 8 * 60 * 1000

mkdirSync(OUT, { recursive: true })
const logFile = `${OUT}/runs.jsonl`

const questions = (() => {
  const text = readFileSync(TEST_FILE, 'utf8')
  const out = []
  for (const line of text.split('\n')) {
    const hit = line.match(/^query\['([A-Za-z0-9]+)'\]\s*=\s*"([\s\S]*)"\s*$/)
    if (hit) out.push({ id: hit[1], text: hit[2].replace(/\\"/g, '"') })
    if (out.length >= TAKEN) break
  }
  return out
})()

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function api(path, body) {
  if (body === undefined) {
    const response = await fetch(`${API}${path}`)
    return response.json()
  }
  const response = await fetch(`${API}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  })
  const text = await response.text()
  if (!response.ok) throw new Error(text || response.statusText)
  return text.startsWith('data:') ? null : (text ? JSON.parse(text) : null)
}

// Count CJK characters after removing SQL fences and inline code
function proseOnly(markdown) {
  return String(markdown || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`[^`]*`/g, ' ')
}

function cjk(text) {
  const hits = proseOnly(text).match(/[\u4e00-\u9fa5]/g)
  return hits ? hits : []
}

async function waitSettled(workspace, since) {
  const started = Date.now()
  let pending = null
  let planCard = false
  let clarifications = 0
  let checkpointCjk = 0
  let checkpointSample = ''
  while (Date.now() - started < RUN_TIMEOUT_MS) {
    await sleep(2500)
    const detail = await api(`/workspaces/${workspace}`)
    if (detail.pending) {
      pending = detail.pending
      // Clarification questions and plan text are user-visible and counted as well
      const pendingText = JSON.stringify(pending.questions || pending.plan || {})
      const hits = (pendingText.match(/[\u4e00-\u9fa5]/g) || [])
      checkpointCjk += hits.length
      if (hits.length && !checkpointSample) checkpointSample = pendingText.slice(0, 200)
      const answers = (pending.questions || []).map((q) => {
        const option = (q.options || []).find((o) => o.id === q.recommended_option_id) || (q.options || [])[0]
        return option ? { question_id: q.id, answer_type: 'choice', option_id: option.id }
          : { question_id: q.id, answer_type: 'manual', text: 'Use your best judgement.' }
      })
      if (pending.hook_type === 'coder_plan_review') planCard = true
      else clarifications += 1
      const body = pending.hook_type === 'coder_plan_review'
        ? { content: '', hook_action: 'approve_plan', language: 'english' }
        : { content: 'Clarification answers.', hook_action: 'answer', clarification_answers: answers, language: 'english' }
      await api(`/workspaces/${workspace}/messages`, body)
      continue
    }
    if (!detail.active_run_id && detail.messages.length >= since)
      return { detail, planCard, clarifications, checkpointCjk, checkpointSample }
  }
  return { detail: await api(`/workspaces/${workspace}`), planCard, clarifications, checkpointCjk, checkpointSample }
}

const workspace = (await api('/workspaces', { name: `lang_check_${Date.now()}`, source_id: 'sales-mysql', language: 'english' }))
const results = []

for (const mode of ['ordinary', 'plan']) {
  for (const question of questions) {
    const before = await api(`/workspaces/${workspace.id}`)
    const baseline = before.messages.length
    const started = Date.now()
    let error = ''
    try {
      await api(`/workspaces/${workspace.id}/messages`, {
        content: question.text, mode, language: 'english'
      })
      const settled = await waitSettled(workspace.id, baseline)
      const after = settled.detail
      const fresh = after.messages.slice(baseline).filter((m) => m.role === 'assistant')
      const text = fresh.map((m) => m.content).join('\n\n')
      const hits = cjk(text)
      const record = {
        mode, question: question.id, workspace: workspace.id,
        durationMs: Date.now() - started, sqlVersion: after.sql_version,
        sessionLanguage: after.language, assistantMessages: fresh.length,
        // A run that produced no assistant text cannot evidence language behaviour either way.
        void: fresh.length === 0,
        planCard: settled.planCard, clarifications: settled.clarifications,
        checkpointCjk: settled.checkpointCjk, checkpointSample: settled.checkpointSample,
        cjkCount: hits.length, cjkSample: hits.slice(0, 20).join(''),
        head: proseOnly(text).replace(/\s+/g, ' ').trim().slice(0, 200), error
      }
      results.push(record)
      appendFileSync(logFile, `${JSON.stringify(record)}\n`)
      console.log(`${mode} ${question.id} cjk=${record.cjkCount} v${record.sqlVersion} ${Math.round(record.durationMs / 1000)}s${record.void ? ' (no output)' : ''}`)
    } catch (e) {
      error = String(e.message || e)
      const record = { mode, question: question.id, workspace: workspace.id, durationMs: Date.now() - started,
        sessionLanguage: 'english', assistantMessages: 0, cjkCount: -1, cjkSample: '', head: '', error }
      results.push(record)
      appendFileSync(logFile, `${JSON.stringify(record)}\n`)
      console.log(`${mode} ${question.id} ERROR ${error.slice(0, 120)}`)
    }
  }
}

const summary = {
  workspace: workspace.id, questions: questions.map((q) => q.id),
  runs: results.length, errors: results.filter((r) => r.error).length,
  voidRuns: results.filter((r) => r.void).length,
  cjkRuns: results.filter((r) => r.cjkCount > 0).length,
  totalCjk: results.reduce((n, r) => n + Math.max(0, r.cjkCount), 0),
  checkpointCjkRuns: results.filter((r) => (r.checkpointCjk || 0) > 0).length,
  totalCheckpointCjk: results.reduce((n, r) => n + (r.checkpointCjk || 0), 0)
}
writeFileSync(`${OUT}/summary.json`, `${JSON.stringify({ summary, results }, null, 2)}\n`, 'utf8')
console.log(JSON.stringify(summary))
