export const manualChoice = '__manual__'

export const clarificationQuestions = (raw = []) => raw.map((value, index) => {
  const question = typeof value === 'string' ? { title: value } : value
  return { ...question, id: String(question.id || `q${index + 1}`),
    title: question.title || question.question || '', options: question.options || [] }
})

export const clarificationDrafts = (questions, saved = []) => Object.fromEntries(questions.map((question) => {
  const answer = saved.find((item) => item.question_id === question.id)
  return [question.id, { selected: answer?.answer_type === 'manual' ? manualChoice :
    answer?.option_id || (question.options.length ? '' : manualChoice),
  text: answer?.answer_type === 'manual' ? answer.answer_text || '' : '' }]
}))

// Language-neutral defaults; the UI passes localized labels so the message matches the locale.
export const clarificationLabels = { header: 'Additional confirmations:', answer: 'Answer' }

export const buildClarificationReply = (checkpoint, questions, drafts, labels = clarificationLabels) => {
  const answers = []
  const summaries = []
  for (const question of questions) {
    const draft = drafts[question.id] || {}
    let label
    if (draft.selected === manualChoice) {
      label = String(draft.text || '').trim()
      if (!label || label.length > 1000) return null
      answers.push({ question_id: question.id, answer_type: 'manual', text: label })
    } else {
      const option = question.options.find((item) => item.id === draft.selected)
      if (!option) return null
      label = option.label
      answers.push({ question_id: question.id, answer_type: 'choice', option_id: option.id })
    }
    summaries.push(`${summaries.length + 1}. ${question.title}\n${labels.answer}: ${label}`)
  }
  if (!answers.length) return null
  return { hook_id: checkpoint.hook_id, clarification_answers: answers,
    content: `${labels.header}\n\n${summaries.join('\n\n')}` }
}
