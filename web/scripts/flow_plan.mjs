// Live interaction: send in plan mode and check that plan review appears and can be approved.
import { createRequire } from 'node:module'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const [url, instruction, out, timeout = '300000'] = process.argv.slice(2)
mkdirSync(dirname(out), { recursive: true })
const browser = await chromium.launch(existsSync(HEADSHELL) ? { executablePath: HEADSHELL } : {})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()) })
page.on('pageerror', (error) => errors.push(String(error)))
await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)

await page.locator('.mode-seg button', { hasText: '规划' }).click()
await page.locator('.composer textarea').fill(instruction)
await page.locator('.send-button').click()

await page.waitForFunction(() => {
  const button = document.querySelector('.send-button')
  return (button && button.textContent.trim() === '发送' && !document.querySelector('.stop-button')) ||
    document.querySelector('.wait-bar') || document.querySelector('.clarify-card')
}, null, { timeout: Number(timeout) })
await page.waitForTimeout(2500)

const report = {
  modeOn: await page.locator('.mode-seg button.on').textContent(),
  waitBar: await page.locator('.wait-bar').count() ? (await page.textContent('.wait-bar')).replace(/\s+/g, ' ').trim() : null,
  approveButton: await page.locator('.wait-bar .bar-primary').count(),
  clarify: await page.locator('.clarify-card').count(),
  errors
}
await page.screenshot({ path: out })

// Click Generate from plan when present to exercise the approval path
if (report.approveButton) {
  await page.locator('.wait-bar .bar-primary').click()
  await page.waitForFunction(() => {
    const button = document.querySelector('.send-button')
    return button && button.textContent.trim() === '发送' && !document.querySelector('.stop-button')
  }, null, { timeout: Number(timeout) })
  await page.waitForTimeout(2000)
  report.afterApprove = (await page.textContent('.page-title')).trim()
  await page.screenshot({ path: out.replace('.png', '_approved.png') })
}
console.log(JSON.stringify(report, null, 2))
await browser.close()
