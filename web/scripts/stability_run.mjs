// Stability driver: create one window per section of s2_shopping_us.py and run the first two questions in normal and plan mode.
// The test file is read-only and no source is modified; every attempt is written to disk so the run can resume.
import { createRequire } from 'node:module'
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const TEST_FILE = 'C:/Users/dell/PycharmProjects/asksql_20250910/asksql_tasks/test/s2_shopping_us.py'
const OUT = 'C:/Users/dell/PycharmProjects/sql-coder-cli/reports/stability'
const BASE = 'http://127.0.0.1:5173'
const API = 'http://127.0.0.1:8777/ask/sql_coder'
const PER_QUESTION_TIMEOUT = 300000

mkdirSync(`${OUT}/shots`, { recursive: true })
const resultsFile = `${OUT}/questions.jsonl`
const stateFile = `${OUT}/done.json`
const rawState = existsSync(stateFile) ? JSON.parse(readFileSync(stateFile, 'utf8')) : {}
const done = rawState.done || rawState
const windows = rawState.windows || {}
const saveState = () => writeFileSync(stateFile, JSON.stringify({ done, windows }, null, 2))

// -- Parse the test file: section comments plus query assignments, first two questions per section --
function parseSections() {
  const lines = readFileSync(TEST_FILE, 'utf8').split('\n')
  const sections = []
  let current = null
  for (const line of lines) {
    const header = line.match(/^#\s*Section\s+(\d+):\s*(.+)$/)
    if (header) {
      current = { index: Number(header[1]), title: header[2].trim(), questions: [] }
      sections.push(current)
      continue
    }
    const item = line.match(/^query\['([A-Za-z0-9]+)'\]\s*=\s*"([\s\S]*)"\s*$/)
    if (item && current && current.questions.length < 2) {
      current.questions.push({ id: item[1], text: item[2].replace(/\\"/g, '"') })
    }
  }
  return sections
}

const only = process.argv[2] ? Number(process.argv[2]) : null
const sections = parseSections().filter((s) => !only || s.index === only)
console.log(`sections=${sections.length} questions=${sections.reduce((n, s) => n + s.questions.length, 0)}`)

async function createWorkspace(name) {
  const post = async (label) => {
    const response = await fetch(`${API}/workspaces`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: label, source_id: 'sales-mysql' })
    })
    return { ok: response.ok, payload: await response.json() }
  }
  let attempt = await post(name)
  if (!attempt.ok && String(attempt.payload.error || '').includes('already exists')) {
    attempt = await post(`${name}_${Date.now().toString().slice(-4)}`)
  }
  if (!attempt.ok) throw new Error(attempt.payload.error || '创建工作区失败')
  return attempt.payload
}

async function apiDetail(id) {
  const response = await fetch(`${API}/workspaces/${id}`)
  return response.json()
}

const browser = await chromium.launch(existsSync(HEADSHELL) ? { executablePath: HEADSHELL } : {})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const consoleErrors = []
page.on('console', (msg) => { if (msg.type() === 'error') consoleErrors.push(msg.text()) })
page.on('pageerror', (error) => consoleErrors.push(String(error)))

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function waitTerminal(before, timeout) {
  const started = Date.now()
  let planCard = false
  let clarifications = 0
  let approveClicks = 0
  while (Date.now() - started < timeout) {
    const card = await page.locator('.clarify-card').count()
    if (card) {
      for (let round = 0; round < 8; round += 1) {
        if (!(await page.locator('.clarify-card').count())) break
        const submit = page.locator('.cc-foot .primary')
        if (!(await submit.count())) break
        if (await submit.isEnabled()) break
        const options = page.locator('.cc-opt:not(.other)')
        if (await options.count()) await options.first().click().catch(() => {})
        await sleep(250)
      }
      const submit = page.locator('.cc-foot .primary')
      if (await submit.count() && await submit.isEnabled()) {
        clarifications += 1
        await submit.click()
        await sleep(1200)
        continue
      }
    }
    const waitBar = page.locator('.wait-bar')
    if (await waitBar.count()) {
      planCard = true
      const approve = page.locator('.wait-bar .bar-primary')
      if (await approve.count() && await approve.isEnabled()) {
        approveClicks += 1
        await approve.click()
        await sleep(1500)
        continue
      }
      // No Generate from plan button: record it and cancel the pending step instead of hanging
      const quiet = page.locator('.wait-bar .bar-quiet')
      if (await quiet.count()) { await quiet.click(); await sleep(1500) }
      continue
    }
    const stop = await page.locator('.stop-button').count()
    const send = page.locator('.send-button')
    const text = (await send.count()) ? (await send.textContent()).trim() : ''
    if (!stop && text === '发送') {
      const busy = await page.locator('.badge.active').count()
      if (!busy) return { planCard, clarifications, approveClicks }
    }
    await sleep(700)
  }
  return { planCard, clarifications, approveClicks, timeout: true }
}

async function runQuestion(section, question, mode) {
  const workspace = section.workspace
  await page.goto(`${BASE}/w/${workspace.id}`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.composer textarea', { timeout: 30000 })
  await sleep(600)
  // Cancel any pending checkpoint left by the previous question; it blocks a mode switch
  for (let guard = 0; guard < 3; guard += 1) {
    if (await page.locator('.wait-bar .bar-quiet').count()) {
      await page.locator('.wait-bar .bar-quiet').click().catch(() => {})
      await sleep(1500)
      continue
    }
    if (await page.locator('.clarify-card .cc-nav .close').count()) {
      await page.locator('.clarify-card .cc-nav .close').click().catch(() => {})
      await sleep(1500)
      continue
    }
    break
  }
  const label = mode === 'plan' ? '规划' : '普通'
  const modeButton = page.locator('.mode-seg button', { hasText: label })
  await page.waitForFunction((text) => {
    const button = [...document.querySelectorAll('.mode-seg button')].find((item) => item.textContent.includes(text))
    return button && !button.disabled
  }, label, { timeout: 30000 })
  await modeButton.click()
  const before = await apiDetail(workspace.id)
  consoleErrors.length = 0
  const started = Date.now()
  let outcome = {}
  let error = ''
  try {
    await page.locator('.composer textarea').fill(question.text)
    await page.locator('.send-button').click()
    // Confirm the round actually started (the send button turns busy/stop); otherwise a missed click looks like completion
    await page.waitForFunction(() => {
      const button = document.querySelector('.send-button')
      return document.querySelector('.stop-button') || document.querySelector('.badge.active') ||
        (button && button.textContent.trim() !== '发送')
    }, null, { timeout: 20000 })
    outcome = await waitTerminal(before.sql_version, PER_QUESTION_TIMEOUT)
    if (!outcome.timeout) {
      // Wait for metadata to refresh
      await sleep(1500)
    }
  } catch (e) {
    error = String(e.message || e)
  }
  const after = await apiDetail(workspace.id)
  const record = {
    section: section.index, sectionTitle: section.title, question: question.id,
    mode, workspace: workspace.id, durationMs: Date.now() - started,
    sqlBefore: before.sql_version, sqlAfter: after.sql_version,
    messagesBefore: (before.messages || []).length, messagesAfter: (after.messages || []).length,
    phase: after.phase, pending: after.pending?.hook_type || null,
    planCard: Boolean(outcome.planCard), clarifications: outcome.clarifications || 0,
    approveClicks: outcome.approveClicks || 0, timeout: Boolean(outcome.timeout),
    error, consoleErrors: [...consoleErrors]
  }
  return record
}

async function attempt(section, question, mode) {
  const key = `s${section.index}:${question.id}:${mode}`
  if (done[key] === 'passed') return null
  let last = null
  for (let tries = 1; tries <= 2; tries += 1) {
    let record
    try {
      record = await runQuestion(section, question, mode)
    } catch (error) {
      record = { section: section.index, sectionTitle: section.title, question: question.id,
        mode, workspace: section.workspace?.id || '', durationMs: 0, sqlBefore: 0, sqlAfter: 0,
        messagesBefore: 0, messagesAfter: 0, phase: '', pending: null, planCard: false,
        clarifications: 0, approveClicks: 0, timeout: false,
        error: String(error.message || error).slice(0, 300), consoleErrors: [] }
    }
    record.attempt = tries
    // Analysis questions may only return a conclusion without a version; a complete flow passes and versioning is recorded separately
    const ok = !record.error && !record.timeout && !record.consoleErrors.length &&
      (record.sqlAfter > record.sqlBefore || record.messagesAfter > record.messagesBefore)
    record.verdict = ok ? 'passed' : 'failed'
    appendFileSync(resultsFile, `${JSON.stringify(record)}\n`)
    console.log(`${key} try${tries} ${record.verdict} ${Math.round(record.durationMs / 1000)}s ` +
      `v${record.sqlBefore}->${record.sqlAfter} plan=${record.planCard} clarify=${record.clarifications}` +
      `${record.error ? ` err=${record.error.slice(0, 120)}` : ''}`)
    if (ok) {
      done[key] = 'passed'
      saveState()
      return record
    }
    last = record
    if (tries === 1) {
      await page.screenshot({ path: `${OUT}/shots/${key.replace(/:/g, '_')}_try1_failed.png` }).catch(() => {})
      await sleep(2000)
    }
  }
  done[key] = 'failed'
  saveState()
  await page.screenshot({ path: `${OUT}/shots/${key.replace(/:/g, '_')}_failed.png` }).catch(() => {})
  return last
}

const summary = []
for (const section of sections) {
  const name = `stab_s${String(section.index).padStart(2, '0')}`
  try {
    if (windows[section.index]) {
      section.workspace = { id: windows[section.index] }
      await apiDetail(section.workspace.id)
      console.log(`window ${name} reused -> ${section.workspace.id}`)
    } else {
      section.workspace = await createWorkspace(name)
      windows[section.index] = section.workspace.id
      saveState()
      console.log(`window ${name} -> ${section.workspace.id}`)
    }
  } catch (error) {
    console.log(`window ${name} create failed: ${error.message}`)
    summary.push({ section: section.index, workspaceError: error.message })
    continue
  }
  for (const mode of ['ordinary', 'plan']) {
    for (const question of section.questions) {
      const record = await attempt(section, question, mode)
      if (record) summary.push(record)
    }
  }
}

writeFileSync(`${OUT}/summary.json`, JSON.stringify(summary, null, 2))
console.log('DONE', summary.length)
await browser.close()
