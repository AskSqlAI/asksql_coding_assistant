// 双语界面与提示浮层的截图：默认英文 → 悬停规划按钮 → 切中文再截。
import { createRequire } from 'node:module'
import { mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')
const HEADSHELL = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'

const [url, dir] = process.argv.slice(2)
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch({ executablePath: HEADSHELL })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
page.on('pageerror', (e) => errors.push(String(e)))

await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForSelector('.composer textarea', { timeout: 30000 })
await page.waitForTimeout(800)

const report = {
  lang: await page.evaluate(() => document.documentElement.lang),
  headerLabels: await page.evaluate(() => [...document.querySelectorAll('.header-actions button, .header-actions .lang-switch button')].map((b) => b.textContent.trim())),
  modeLabels: await page.evaluate(() => [...document.querySelectorAll('.mode-seg button')].map((b) => b.textContent.trim()))
}

// 悬停「规划 / Plan」，检查提示是否完整可读（此前被面板裁切）
const planButton = page.locator('.mode-seg button').last()
await planButton.hover()
await page.waitForTimeout(700)
const tip = page.locator('.n-tooltip').last()
report.tooltipVisible = await tip.isVisible().catch(() => false)
report.tooltipText = report.tooltipVisible ? (await tip.innerText()).replace(/\s+/g, ' ').trim() : ''
report.tooltipBox = report.tooltipVisible ? await tip.boundingBox() : null
await page.screenshot({ path: `${dir}/10_tooltip_en.png` })

// 切中文
await page.locator('.lang-switch button', { hasText: '中文' }).click()
await page.waitForTimeout(600)
report.afterSwitch = {
  lang: await page.evaluate(() => document.documentElement.lang),
  modeLabels: await page.evaluate(() => [...document.querySelectorAll('.mode-seg button')].map((b) => b.textContent.trim())),
  header: await page.evaluate(() => document.querySelector('.page-title')?.textContent.trim())
}
await page.locator('.mode-seg button').last().hover()
await page.waitForTimeout(700)
const tipZh = page.locator('.n-tooltip').last()
report.tooltipZh = await tipZh.isVisible().catch(() => false) ? (await tipZh.innerText()).replace(/\s+/g, ' ').trim() : ''
await page.screenshot({ path: `${dir}/11_tooltip_zh.png` })

console.log(JSON.stringify({ ...report, errors }, null, 2))
await browser.close()
