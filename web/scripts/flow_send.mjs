// Live interaction: send one revision instruction from the editor, wait for the run, then screenshot and report the version change.
import { createRequire } from 'node:module'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const [url, instruction, out, timeout = '240000'] = process.argv.slice(2)
if (!url || !instruction || !out) {
  console.error('usage: node flow_send.mjs <url> "<instruction>" <out.png> [timeoutMs]')
  process.exit(2)
}

mkdirSync(dirname(out), { recursive: true })
const browser = await chromium.launch(existsSync(HEADSHELL) ? { executablePath: HEADSHELL } : {})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()) })
page.on('pageerror', (error) => errors.push(String(error)))

await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)
const before = await page.textContent('.page-title')

const composer = page.locator('.composer textarea')
await composer.fill(instruction)
await page.locator('.send-button').click()
await page.waitForTimeout(3500)
await page.screenshot({ path: out.replace('.png', '_live.png') })

// Wait for the run: the send button returns to Send and no busy indicator remains
await page.waitForFunction(() => {
  const button = document.querySelector('.send-button')
  return button && button.textContent.trim() === '发送' && !document.querySelector('.stop-button')
}, null, { timeout: Number(timeout) })
await page.waitForTimeout(1500)

const after = await page.textContent('.page-title')
const steps = await page.locator('.step').count()
const messages = await page.locator('.result').count()
await page.screenshot({ path: out })
console.log(JSON.stringify({ before: before.trim(), after: after.trim(), steps, messages, errors }, null, 2))
await browser.close()
