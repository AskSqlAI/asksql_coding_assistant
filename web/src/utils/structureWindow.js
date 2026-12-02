const WIDTH = 980
const HEIGHT = 880

/**
 * Standalone data-structure page.
 *
 * Like kpy: open a new window without the rail. The difference is the sourceId in the window name:
 * without it a second database would replace the first database's window.
 */
export const openStructureWindow = (sourceId = '') => {
  const left = Math.max(0, (window.screen.availWidth - WIDTH) / 2)
  const top = Math.max(0, (window.screen.availHeight - HEIGHT) / 2)
  const url = sourceId ? `/structure?source=${encodeURIComponent(sourceId)}` : '/structure'
  const name = sourceId ? `data-structure-${sourceId}` : 'data-structure'
  const popup = window.open(url, name,
    `width=${WIDTH},height=${HEIGHT},left=${left},top=${top},resizable=yes,scrollbars=yes`)
  popup?.focus?.()
}
