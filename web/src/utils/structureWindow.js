const WIDTH = 980
const HEIGHT = 880

/**
 * 数据结构独立页。
 *
 * 与 kpy 一致：新开窗口、不带图标栏。区别是窗口名带 sourceId —— 语义文件有多个，
 * 不带 source 会让第二个库把第一个库的窗口顶掉。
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
