// Panel and dialog screenshots: review diff, version history, new session, validation results.
import { createRequire } from 'node:module'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const [url, dir] = process.argv.slice(2)
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch(existsSync(HEADSHELL) ? { executablePath: HEADSHELL } : {})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()) })
page.on('pageerror', (error) => errors.push(String(error)))
await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForTimeout(1000)

const report = {}
report.reviewBar = await page.locator('.review-bar').count() ? (await page.textContent('.review-bar')).replace(/\s+/g, ' ').trim() : null
await page.screenshot({ path: `${dir}/05_workspace_committed.png` })

// Expand the diff
if (await page.locator('.review-bar button').count()) {
  const buttons = page.locator('.review-bar .rb-mini')
  const last = buttons.nth(await buttons.count() - 1)
  await last.click()
  await page.waitForTimeout(900)
  report.detailOpen = (await page.textContent('.review-bar')).includes('收起差异')
  await page.screenshot({ path: `${dir}/06_review_detail.png` })
  await last.click()
  await page.waitForTimeout(400)
}

// Validate the query against the real database
await page.locator('.sql-tools button', { hasText: '验证查询' }).click()
await page.waitForTimeout(1000)
await page.waitForFunction(() => !document.querySelector('.sql-tools button')?.textContent.includes('验证中'), null, { timeout: 90000 })
await page.waitForTimeout(1500)
report.rows = await page.locator('.sql-debug-table tbody tr').count()
report.verification = (await page.textContent('.section-title span')).trim()
await page.screenshot({ path: `${dir}/07_validate_real_db.png` })

// Version history
await page.locator('.header-actions button', { hasText: '历史' }).click()
await page.waitForTimeout(1500)
report.historyOptions = await page.locator('.n-base-selection').count()
report.historyPreview = (await page.locator('.modal-body pre').count()) > 0
await page.screenshot({ path: `${dir}/08_history_modal.png` })
await page.keyboard.press('Escape')
await page.waitForTimeout(500)

// New session
await page.locator('.header-actions button', { hasText: '新增对话' }).click()
await page.waitForTimeout(800)
await page.screenshot({ path: `${dir}/09_create_modal.png` })

console.log(JSON.stringify({ ...report, errors }, null, 2))
await browser.close()
