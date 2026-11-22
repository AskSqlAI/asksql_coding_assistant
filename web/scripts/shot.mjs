// 截图脚本：用参考项目已安装的 Playwright（同一台机器、同一浏览器版本）抓真实页面。
import { createRequire } from 'node:module'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const require = createRequire(resolve('C:/Users/dell/PycharmProjects/ask-SQL-web-manager/package.json'))
const { chromium } = require('playwright')

const [url, out, width = '1440', height = '900'] = process.argv.slice(2)
if (!url || !out) {
  console.error('usage: node shot.mjs <url> <out.png> [width] [height]')
  process.exit(2)
}

mkdirSync(dirname(out), { recursive: true })
const headless = 'C:/Users/dell/AppData/Local/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-win64/chrome-headless-shell.exe'
const browser = await chromium.launch(existsSync(headless) ? { executablePath: headless } : {})
const page = await browser.newPage({ viewport: { width: Number(width), height: Number(height) }, deviceScaleFactor: 2 })
const errors = []
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()) })
page.on('pageerror', (error) => errors.push(String(error)))
await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForTimeout(1200)
await page.screenshot({ path: out, fullPage: false })
console.log(JSON.stringify({ out, errors }, null, 2))
await browser.close()
