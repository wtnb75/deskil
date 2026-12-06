// Pure view model of the progress pane: no `$`, so tests call it directly.

import type { Row, RunInfo, Snapshot, StateInfo } from '../types'

const INSTALL = 'uv tool install git+https://github.com/wtnb75/deskil'
const UPGRADE = 'Run: uv tool upgrade deskil'

export const CANNOT_RUN = `Cannot run deskil. If it is missing: ${INSTALL}`
const TOO_OLD = `deskil is too old for this panel. ${UPGRADE}`
const UNREADABLE = `Cannot read deskil output. ${UPGRADE}`
const PANEL_OLD =
  'This panel is older than deskil. Run: claude plugin update deskil-panel@deskil (then restart)'

const failed = (error: string): Snapshot => ({ runs: [], error })

/** Turns what `deskil flow progress --json` did into a snapshot. */
export function readProgress(
  exitCode: number,
  stdout: string,
  stderr: string,
): Snapshot {
  if (exitCode !== 0) {
    if (stderr.includes('invalid choice') && stderr.includes('progress'))
      return failed(TOO_OLD)
    const last = stderr.trim().split('\n').at(-1) || `exit code ${exitCode}`

    return failed(`deskil flow progress failed: ${last}. ${UPGRADE}`)
  }
  try {
    const data = JSON.parse(stdout)
    // Checked first: a newer schema may have reshaped the rest.
    if (typeof data?.schema === 'number' && data.schema > 1)
      return failed(PANEL_OLD)
    if (data?.schema !== 1 || !Array.isArray(data.runs))
      return failed(UNREADABLE)

    return { runs: data.runs, error: null }
  } catch {
    return failed(UNREADABLE)
  }
}

export function formatElapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000))
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m`

  return `${Math.floor(minutes / 60)}h${String(minutes % 60).padStart(2, '0')}m`
}

// "  3m" since `from`, plus `before` ms; an ended run stops at its last update.
function elapsed(run: RunInfo, from: string | null, now: number, before = 0): string {
  if (from === null) return ''
  const until = run.status === 'ended' ? Date.parse(run.updated_at) : now

  return `  ${formatElapsed(until - Date.parse(from) + before)}`
}

function currentRow(run: RunInfo, state: StateInfo | undefined, count: string, now: number): Row {
  const waits = run.status === 'running' && state?.gate === true
  // A revisited state shows the total over its visits, like the finished rows.
  const before = (state?.spent ?? 0) * 1000
  const text = `▶ ${run.current}${count}${elapsed(run, run.current_since, now, before)}`

  return waits
    ? { text: `${text}  waiting for approval`, tone: 'gate' }
    : { text, tone: 'current' }
}

// "  3m" for time spent in finished visits, "  wait 3m" for a gate (an approval wait).
function spentText(state: StateInfo): string {
  if (state.spent === null || state.spent === undefined) return ''
  const text = formatElapsed(state.spent * 1000)

  return state.gate ? `  wait ${text}` : `  ${text}`
}

function visitCount(state: StateInfo): string {
  if (state.visits < 2) return ''
  const limit = state.max_visits === null ? '' : `/${state.max_visits}`

  return ` ×${state.visits}${limit}`
}

// The state list in definition order, and the index of the current state's row.
function stateRows(run: RunInfo, now: number): { list: Row[]; anchor: number } {
  const list: Row[] = []
  const at = run.states.findIndex(state => state.id === run.current)
  const firstEnd = run.states.findIndex(state => state.end)
  // A group is unfolded once the run is or has been inside it.
  const open = new Set(
    run.states
      .filter((state, i) => i === at || state.visits > 0)
      .map(state => state.group),
  )
  const folded = new Set<string>()
  let anchor = 0
  let hiddenEnds = 0
  if (at < 0)
    list.push({
      text: `▶ ${run.current} (not in the definition)`,
      tone: 'current',
    })
  run.states.forEach((state, i) => {
    const reached = i === at || state.visits > 0
    if (state.end && i !== firstEnd && !reached) {
      hiddenEnds += 1

      return
    }
    if (state.group !== null && !open.has(state.group)) {
      if (!folded.has(state.group))
        list.push({ text: `▸ ${state.group} (collapsed)`, tone: 'plain' })
      folded.add(state.group)

      return
    }
    if (i === at) {
      anchor = list.length
      list.push(currentRow(run, state, visitCount(state), now))
      for (const { label, goto } of state.next) {
        const from = label === null ? '' : `${label} `
        list.push({ text: `    ${from}→ ${goto}`, tone: 'plain' })
      }

      return
    }
    const [mark, tone]: [string, Row['tone']] =
      state.visits > 0 ? ['✓', 'done'] : i < at ? ['·', 'skipped'] : [' ', 'plain']
    list.push({
      text: `${mark} ${state.id}${visitCount(state)}${spentText(state)}`,
      tone,
    })
  })
  if (hiddenEnds > 0)
    list.push({ text: `▸ other ends: ${hiddenEnds}`, tone: 'plain' })

  return { list, anchor }
}

// At most `room` rows around `anchor`, saying how many rows were left out.
function windowRows(list: Row[], anchor: number, room: number): Row[] {
  if (list.length <= room) return list
  const above = (n: number): Row => ({ text: `… ${n} more above`, tone: 'note' })
  const below = (n: number): Row => ({ text: `… ${n} more below`, tone: 'note' })
  const current = list.slice(anchor, anchor + 1)
  if (room < 2) return current
  if (room === 2)
    return anchor > 0
      ? [above(anchor), ...current]
      : [...current, below(list.length - 1)]
  // Both markers take a row; a third of the rest stays before the current one.
  let start = anchor - Math.floor((room - 3) / 3)
  if (start <= 0) return [...list.slice(0, room - 1), below(list.length - room + 1)]
  if (start + room - 2 >= list.length) {
    start = list.length - room + 1

    return [above(start), ...list.slice(start)]
  }
  const end = start + room - 2

  return [above(start), ...list.slice(start, end), below(list.length - end)]
}

/** The rows of the pane, fitted to `bodyRows` with the current state in view. */
export function paneRows(
  snapshot: Snapshot,
  now: number,
  bodyRows: number,
): Row[] {
  // An error stands alone and ends in a command to run: it must show whole.
  if (snapshot.error !== null)
    return [{ text: snapshot.error, tone: 'note', wrap: true }]
  const run =
    snapshot.runs.find(one => one.status === 'running') ?? snapshot.runs[0]
  if (run === undefined)
    return [{ text: 'No flow runs in this session.', tone: 'note' }]
  const head: Row[] = [
    {
      text: `${run.name}  ${run.status}${elapsed(run, run.started_at, now)}`,
      tone: 'header',
    },
  ]
  const tail: Row[] = snapshot.runs
    .filter(one => one !== run && one.status === 'running')
    .map(one => ({
      text: `also running: ${one.name} — ${one.current}`,
      tone: 'plain',
    }))
  // The pane shows its first rows: leave one of them below the head rows.
  const fit = () => head.slice(0, Math.max(0, bodyRows - 1))
  if (run.definition_state === 'missing') {
    head.push({ text: 'definition not found', tone: 'note' })

    return [...fit(), currentRow(run, undefined, '', now), ...tail]
  }
  if (run.definition_state === 'changed')
    head.push({ text: 'definition changed since the run started', tone: 'note' })
  const { list, anchor } = stateRows(run, now)
  const shown = fit()
  const room = Math.max(1, bodyRows - shown.length - tail.length)

  return [...shown, ...windowRows(list, anchor, room), ...tail]
}

export function shouldAutoOpen(
  snapshot: Snapshot,
  trigger: 'start' | 'flow',
  sessionId: string,
  dismissedIn: string | null,
  openedIn: string | null,
): boolean {
  // An error alone is worth a pane only once the session is known to use flows.
  const worth =
    snapshot.runs.length > 0 || (trigger === 'flow' && snapshot.error !== null)

  return worth && dismissedIn !== sessionId && openedIn !== sessionId
}

/** The session the pane stays closed in, after a close of the given kind. */
export function dismissedAfterClose(
  kind: 'plugin' | 'person' | 'unload',
  sessionId: string,
  dismissedIn: string | null,
): string | null {
  return kind === 'person' ? sessionId : dismissedIn
}
