// Claude Code pane behavior; the pure view model lives in view.ts and is shared
// with other coding-agent adapters through shared/panel/model.ts.

import type { Snapshot } from './view'

export {
  CANNOT_RUN,
  formatElapsed,
  PANEL_OLD,
  paneRows,
  readProgress,
  TOO_OLD,
  UNREADABLE,
} from './view'
export type {
  NextStep,
  Row,
  RowTone,
  RunInfo,
  Snapshot,
  StateInfo,
} from './view'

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
