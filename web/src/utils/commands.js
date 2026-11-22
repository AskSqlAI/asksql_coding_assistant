// 快捷命令：与参考界面同一份分组与 id；id 保持语言无关，文案走 i18n。
export const coderCommandGroups = [
  {
    key: 'coder_cmd_group_general',
    items: [
      { id: 'sql_explain', label: '/sql_explain', descKey: 'coder_cmd_explain_desc' },
      { id: 'sql_fix', label: '/sql_fix', descKey: 'coder_cmd_fix_desc' }
    ]
  },
  {
    key: 'coder_cmd_group_profile',
    items: [
      { id: 'sp', label: '/sp', descKey: 'coder_cmd_sp_desc' }
    ]
  }
]

export const coderCommands = coderCommandGroups.flatMap((group) => group.items)

export const parseCoderCommands = (value) => {
  let content = String(value || '').trimStart()
  const commands = []
  while (true) {
    const match = content.match(/^\/([a-z_]+)(?:\s+|$)/i)
    if (!match) break
    const id = match[1].toLowerCase()
    if (!coderCommands.some((item) => item.id === id)) return { commands, content, unknown: id }
    commands.push(id)
    content = content.slice(match[0].length).trimStart()
  }
  return { commands, content, unknown: '' }
}

// CodeMirror 用 UTF-16 偏移，Python 用 Unicode 码点。
export const coderSqlTarget = (sql, version, selection) => {
  const from = selection?.start || 0
  const to = selection?.end > from ? selection.end : sql.length
  const start = selection?.end > from ? from : 0
  return { reference: `sql_v${version}`, start: Array.from(sql.slice(0, start)).length,
    end: Array.from(sql.slice(0, to)).length }
}
