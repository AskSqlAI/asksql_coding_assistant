// Event-stream state machine: fold bridge events into messages, steps and pending checkpoints.
// Event names and fields follow the reference contract so the UI renders them with the same logic.
export const MAX_HISTORY_MESSAGES = 200
export const MAX_HISTORY_STEPS = 40

const trimHistory = (state) => {
  const overflow = state.messages.length - MAX_HISTORY_MESSAGES
  if (overflow > 0) state.messages.splice(0, overflow)
  const keep = new Set()
  for (const message of state.messages) if (message.run_id) keep.add(message.run_id)
  if (state.runId) keep.add(state.runId)
  for (const runId of Object.keys(state.steps)) if (!keep.has(runId)) delete state.steps[runId]
  const left = Object.keys(state.steps)
  if (left.length > MAX_HISTORY_STEPS) {
    for (const runId of left.slice(0, left.length - MAX_HISTORY_STEPS)) delete state.steps[runId]
  }
}

export const createStreamState = (messages = []) => ({
  messages: [...messages].slice(-MAX_HISTORY_MESSAGES), runId: '', sequence: 0, streaming: false,
  progress: '', pending: null, error: '', terminal: false, terminalType: '',
  steps: {}, draft: null, changeCommitted: false
})

export const applyEvent = (state, event, workspace) => {
  if (event.run_id && state.runId && event.run_id !== state.runId && event.type === 'run.started') {
    state.runId = event.run_id
    state.sequence = 0
    state.draft = null
  }
  if (event.sequence !== undefined && event.sequence <= state.sequence) return
  if (event.sequence !== undefined) state.sequence = event.sequence
  if (event.run_id && !state.runId) state.runId = event.run_id
  const find = () => state.messages.find((item) => item.message_id === event.message_id)
  const draftOf = () => (state.draft && state.draft.message_id === event.message_id ? state.draft : null)
  const stepList = () => {
    const key = event.run_id || state.runId || ''
    if (!state.steps[key]) state.steps[key] = []
    return state.steps[key]
  }

  if (event.type === 'run.started') {
    state.streaming = true
    state.terminal = false
    // A new turn starts before any archiving does: the previous turn's "saved" must not ride
    // along with it, and the job is only dispatched once this run ends.
    if (workspace?.memory) workspace.memory = { ...workspace.memory, status: 'idle' }
    state.terminalType = ''
    state.draft = null
    state.changeCommitted = false
    state.steps[event.run_id] = []
    workspace.active_run_id = event.run_id
    if (event.phase) workspace.phase = event.phase
    if (['ordinary', 'plan'].includes(event.mode)) workspace.mode = event.mode
    if (['general', 'sp'].includes(event.coding_profile)) workspace.coding_profile = event.coding_profile
    workspace.pending = null
    state.pending = null
  } else if (event.type === 'message.start') {
    state.draft = { message_id: event.message_id, run_id: event.run_id, content: '' }
  } else if (event.type === 'message.delta') {
    const draft = draftOf()
    if (draft) draft.content += event.text || ''
    else if (!state.draft) state.draft = { message_id: event.message_id, run_id: event.run_id, content: event.text || '' }
  } else if (event.type === 'message.end') {
    const draft = draftOf()
    const text = draft ? draft.content : ''
    const artifact = event.artifact || null
    if (event.temporary && !artifact) {
      stepList().push({ kind: 'thought', message_id: event.message_id, text })
    } else {
      const existing = find()
      if (existing) Object.assign(existing, { content: text || existing.content, ended: true, temporary: !!event.temporary, artifact })
      else state.messages.push({ role: 'assistant', message_id: event.message_id, run_id: event.run_id,
        content: text, ended: true, temporary: !!event.temporary, artifact })
    }
    trimHistory(state)
    state.draft = null
  } else if (event.type === 'message.artifact') {
    const message = find()
    if (message) message.artifact = event.artifact || message.artifact
  } else if (event.type === 'reasoning.start') {
    stepList().push({ kind: 'reasoning', message_id: event.message_id, text: '', opened: true })
  } else if (event.type === 'reasoning.delta') {
    const list = stepList()
    const step = list.find((item) => item.message_id === event.message_id)
    if (step) step.text += event.text || ''
    else list.push({ kind: 'reasoning', message_id: event.message_id, text: event.text || '', opened: true })
  } else if (event.type === 'reasoning.end') {
    const step = stepList().find((item) => item.message_id === event.message_id)
    if (step) { step.opened = false; step.chars = event.chars || (step.text || '').length }
  } else if (event.type === 'memory.status') {
    // Archiving is dispatched after the receipt, so this is the moment memory work really starts.
    if (workspace.memory) workspace.memory = { ...workspace.memory, status: event.status || 'idle' }
  } else if (event.type === 'tool.status') {
    stepList().push({ kind: 'tool', text: event.text || '', tool_name: event.tool_name || '' })
  } else if (event.type === 'hook.required') {
    state.pending = event.checkpoint
    workspace.pending = event.checkpoint
    workspace.phase = event.checkpoint?.hook_type === 'coder_plan_review'
      ? 'awaiting_plan_review' : 'awaiting_clarification'
    if (event.checkpoint?.plan_version) workspace.plan_version = event.checkpoint.plan_version
  } else if (event.type === 'artifact.committed') {
    const version = event.revision?.version
    if (version) {
      workspace.sql_version = version
      state.changeCommitted = true
    }
  } else if (event.type === 'run.reset') {
    // The run was replaced by a different one: this stream is no longer its live source. Keeping
    // it open would make every later re-render re-apply a stale run_id.
    state.streaming = false
    state.terminal = false
    state.runId = ''
  } else if (['run.waiting', 'run.completed', 'run.partial', 'run.cancelled', 'run.failed'].includes(event.type)) {
    state.streaming = false
    state.terminal = true
    state.terminalType = event.type
    state.progress = ''
    state.draft = null
    if (event.memory) workspace.memory = event.memory
    state.error = event.error || ''
    // The view renders `coder_err_<code>`; without this the code never reaches it and every
    // status falls back to the raw text (which a partial round no longer carries).
    state.errorCode = event.error_code || ''
    workspace.active_run_id = ''
    if (event.phase) workspace.phase = event.phase
    if (event.type === 'run.waiting') {
      workspace.pending = event.pending || null
      state.pending = event.pending || null
    } else {
      workspace.pending = event.pending || null
      state.pending = event.pending || null
    }
    trimHistory(state)
  }
}

export const consumeSse = (buffer, apply, flush = false) => {
  const normalized = buffer.replace(/\r\n/g, '\n')
  const frames = normalized.split('\n\n')
  const tail = flush ? '' : frames.pop()
  for (const frame of frames) {
    const data = frame.split('\n').filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart()).join('\n')
    if (data) apply(JSON.parse(data))
  }
  return tail
}
