// Live interaction: answer the clarification card (first option per question), then wait for the run.
import { createRequire } from 'node:module'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const [url, out, timeout = '240000'] = process.argv.slice(2)
mkdirSync(dirname(out), { recursive: true })
const browser = await chromium.launch(existsSync(HEADSHELL) ? { executablePath: HEADSHELL } : {})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()) })
page.on('pageerror', (error) => errors.push(String(error)))
await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)

if (!(await page.locator('.clarify-card').count())) {
  console.log(JSON.stringify({ skipped: '当前没有澄清卡片' }))
  await browser.close()
  process.exit(0)
}

// Pick the first option of each question (skipping the free-text choice) until Confirm is enabled.
for (let round = 0; round < 8; round += 1) {
  const submit = page.locator('.cc-foot .primary')
  if (await submit.isEnabled()) break
  const options = page.locator('.cc-opt:not(.other)')
  const count = await options.count()
  if (count) await options.first().click()
  await page.waitForTimeout(350)
}
await page.screenshot({ path: out.replace('.png', '_answered.png') })
await page.locator('.cc-foot .primary').click()

await page.waitForFunction(() => {
  const button = document.querySelector('.send-button')
  return (button && button.textContent.trim() === '发送' && !document.querySelector('.stop-button')) ||
    document.querySelector('.wait-bar') || document.querySelector('.clarify-card')
}, null, { timeout: Number(timeout) })
await page.waitForTimeout(2000)
const title = (await page.textContent('.page-title')).trim()
const waitBar = await page.locator('.wait-bar').count()
await page.screenshot({ path: out })
console.log(JSON.stringify({ title, waitBar, errors }, null, 2))
await browser.close()
