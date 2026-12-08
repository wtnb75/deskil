// A pane beside the conversation showing where the session's flow runs are.

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import {
  CANNOT_RUN,
  dismissedAfterClose,
  paneRows,
  readProgress,
  shouldAutoOpen,
} from './model'
import type { Row, Snapshot } from '../types'

const PANE = 'deskil-panel'
const TITLE = 'deskil flow'
// A narrow dock fits the state ids; a width the person set wins over it.
const OPEN = { id: PANE, title: TITLE, columns: 40 }
const COMMAND = 'deskil-panel'
const FLOW_COMMAND = /\bdeskil\s+flow\s+(start|next)\b/
const TICK_MS = 10_000
const TIMEOUT_MS = 10_000

const EMPTY: Snapshot = { runs: [], error: null }
const snapshot = atom(
  { plugin: 'deskil-panel', key: 'snapshot' } as const,
  EMPTY,
  { shape: 'snapshot-1' },
)
// The session in which the person closed the pane.
const dismissedIn = atom(
  { plugin: 'deskil-panel', key: 'dismissedIn' } as const,
  null as string | null,
)
const clockNow = atom({ plugin: 'deskil-panel', key: 'now' } as const, 0)

const STYLE: Record<Row['tone'], object> = {
  header: { bold: true },
  current: { bold: true, color: 'claude' },
  gate: { bold: true, color: 'warning' },
  done: { color: 'success' },
  skipped: { dimColor: true },
  plain: {},
  note: { dimColor: true },
}

async function fetchSnapshot(
  $: EngineInterface,
  sessionId: string,
): Promise<Snapshot> {
  try {
    const ran = await $.process.run(
      ['deskil', 'flow', 'progress', '--session', sessionId, '--json'],
      { cwd: await $.session.cwd(), timeoutMs: TIMEOUT_MS },
    )

    return readProgress(ran.exitCode, ran.stdout, ran.stderr)
  } catch {
    // Not started (not installed) or killed by the timeout.
    return { runs: [], error: CANNOT_RUN }
  }
}

// The session the pane was opened in; a reload starts over and reopens it.
let openedIn: string | null = null
// The session of the latest fetch.
let fetchedFor: string | null = null

// Fetches overlap: numbered as they start, so a late one cannot undo a newer.
let started = 0
let applied = 0

async function refresh(
  $: EngineInterface,
  trigger: 'start' | 'flow',
): Promise<void> {
  const order = ++started
  const sessionId = await $.session.id()
  fetchedFor = sessionId
  const fresh = await fetchSnapshot($, sessionId)
  const now = await $.clock.now()
  if (order < applied) return
  applied = order
  await update($, clockNow, () => now)
  // Checked again: a newer fetch may have been applied during the write above.
  await update($, snapshot, before => (order === applied ? fresh : before))
  const closed = await read($, dismissedIn)
  if (shouldAutoOpen(fresh, trigger, sessionId, closed, openedIn)) {
    openedIn = sessionId
    await $.ui.open(OPEN)
  }
}

// The panel is never worth failing what it watches.
function refreshLater($: EngineInterface, trigger: 'start' | 'flow'): void {
  void refresh($, trigger).catch(() => {})
}

// Fetches for another session, and redraws the elapsed times while a run is
// running. `/clear` and a resume bind another session without a `session.start`,
// and a `classic.SessionStart` hook does not run under some managed policies.
async function tick($: EngineInterface): Promise<void> {
  if ((await $.session.id()) !== fetchedFor) return refresh($, 'start')
  const { runs } = await read($, snapshot)
  if (!runs.some(run => run.status === 'running')) return
  const now = await $.clock.now()
  await update($, clockNow, () => now)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: COMMAND,
      description: 'Show the progress of the deskil flow runs in a pane',
    })
    // A reload stops the timers, so each start sets one.
    $.clock.every(TICK_MS, () => void tick($).catch(() => {}))
    refreshLater($, 'start')

    return next(e)
  })

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    const ran = await next(e)
    if (FLOW_COMMAND.test(e.command)) refreshLater($, 'flow')

    return ran
  })

  on('command.run', { command: COMMAND }, async $ => {
    await update($, dismissedIn, () => null)
    // Opened below, at any width; the refresh need not open it too.
    openedIn = await $.session.id()
    await refresh($, 'start')
    await $.ui.open(OPEN)

    return { text: 'Flow panel opened.' }
  })

  on('ui.close', { id: PANE }, async ($, e, next) => {
    try {
      const sessionId = await $.session.id()
      await update($, dismissedIn, before =>
        dismissedAfterClose(e.origin.kind, sessionId, before),
      )
    } catch {
      // The close matters more than remembering it.
    }

    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text } = $.ui.resolve(e)
    const rows = paneRows(
      await read($, snapshot),
      await read($, clockNow),
      e.props.scroll.bodyRows,
    )

    return (
      <Box flexDirection="column">
        {rows.map(row => (
          <Text {...STYLE[row.tone]} wrap={row.wrap ? 'wrap' : 'truncate-end'}>
            {row.text}
          </Text>
        ))}
      </Box>
    )
  })
}
