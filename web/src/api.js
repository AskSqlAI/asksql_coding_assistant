import i18n from './i18n.js'

const BASE = '/ask'

// The backend returns an error code plus an English fallback; the UI language decides the text.
const errorText = (code, fallback) => {
  const key = code ? `api_err_${code}` : ''
  return key && i18n.global.te(key) ? i18n.global.t(key) : (fallback || i18n.global.t('request_failed'))
}

const parse = async (response) => {
  const text = await response.text()
  let payload = null
  try { payload = text ? JSON.parse(text) : null } catch { payload = null }
  if (!response.ok) {
    const code = payload?.error_code || ''
    const error = new Error(errorText(code, payload?.error || response.statusText))
    error.status = response.status
    error.code = code
    throw error
  }
  return payload
}

export const request = {
  get: (path) => fetch(`${BASE}${path}`).then(parse),
  post: (path, body) => fetch(`${BASE}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {})
  }).then(parse),
  put: (path, body) => fetch(`${BASE}${path}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {})
  }).then(parse),
  del: (path) => fetch(`${BASE}${path}`, { method: 'DELETE' }).then(parse)
}

// POST + SSE: one connection streams events and is closed when the stream ends.
export const streamRequest = async (path, body, onEvent, signal) => {
  const response = await fetch(`${BASE}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body ?? {}), signal
  })
  if (!response.ok) {
    const text = await response.text()
    let message = text || response.statusText
    try { message = JSON.parse(text).error || message } catch { /* keep the original text */ }
    throw new Error(message)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const frames = buffer.replace(/\r\n/g, '\n').split('\n\n')
      buffer = frames.pop() || ''
      for (const frame of frames) {
        const data = frame.split('\n').filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart()).join('\n')
        if (data) onEvent(JSON.parse(data))
      }
    }
    buffer += decoder.decode()
    for (const frame of buffer.replace(/\r\n/g, '\n').split('\n\n')) {
      const data = frame.split('\n').filter((line) => line.startsWith('data:'))
        .map((line) => line.slice(5).trimStart()).join('\n')
      if (data) onEvent(JSON.parse(data))
    }
  } finally {
    reader.releaseLock()
  }
}
