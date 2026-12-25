// Entry point for coding-agent adapters that want the deskil progress pane view model.
// The Claude Code panel plugin keeps the canonical copy so that its plugin folder stays
// self-contained; this module exposes the same pure functions and types.

export {
  CANNOT_RUN,
  formatElapsed,
  PANEL_OLD,
  paneRows,
  readProgress,
  TOO_OLD,
  UNREADABLE,
} from '../../plugins/deskil-panel/hooks/view'
export type {
  NextStep,
  Row,
  RowTone,
  RunInfo,
  Snapshot,
  StateInfo,
} from '../../plugins/deskil-panel/hooks/view'
