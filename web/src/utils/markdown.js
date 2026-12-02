// Markdown rendering for the chat pane: one parser instance plus a result cache (same implementation as the reference UI).
import MarkdownIt from 'markdown-it'
import i18n from '@/i18n.js'

const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })
const fence = markdown.renderer.rules.fence
markdown.renderer.rules.fence = (tokens, index, options, env, self) => {
  if (tokens[index].info.trim().toLowerCase() !== 'sql') return fence(tokens, index, options, env, self)
  const label = i18n.global.t('coder_chat_not_verified')
  return `<div class="code"><div class="code-top"><b>SQL</b><span>${label}</span></div>`
    + `<pre><code>${markdown.utils.escapeHtml(tokens[index].content)}</code></pre></div>`
}

const SQL_FENCE = /```sql[^\n]*\n[\s\S]*?```/gi
const CACHE_LIMIT = 800
const cache = new Map()

const fingerprint = (text) => {
  let hash = 5381
  for (let index = 0; index < text.length; index += 1) hash = ((hash * 33) ^ text.charCodeAt(index)) >>> 0
  return hash.toString(36)
}

const cacheKey = (kind, text) => `${i18n.global.locale.value}|${kind}|${text.length}|${fingerprint(text)}`

const remember = (key, html) => {
  if (cache.size >= CACHE_LIMIT) cache.clear()
  cache.set(key, html)
  return html
}

export const renderMarkdown = (content) => {
  const raw = String(content ?? '')
  if (!raw) return ''
  const key = cacheKey('md', raw)
  const hit = cache.get(key)
  return hit !== undefined ? hit : remember(key, markdown.render(raw))
}

export const renderMessage = (content, artifact) => {
  const raw = String(content ?? '')
  if (!raw) return ''
  const kind = artifact?.kind === 'sql' ? 'sql' : 'md'
  const key = cacheKey(kind, raw)
  const hit = cache.get(key)
  if (hit !== undefined) return hit
  if (kind === 'md') return remember(key, markdown.render(raw))
  const stripped = raw.replace(SQL_FENCE, '').trim()
  return remember(key, stripped ? markdown.render(stripped) : '')
}
