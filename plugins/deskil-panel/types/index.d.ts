export type NextStep = { label: string | null; goto: string }

export type StateInfo = {
  id: string
  group: string | null
  visits: number
  // Seconds in finished visits; null if none, absent from an older deskil.
  spent?: number | null
  max_visits: number | null
  gate: boolean
  end: boolean
  next: NextStep[]
}

// One run as `deskil flow progress --json` prints it.
export type RunInfo = {
  run_id: string
  definition: string
  name: string
  status: 'running' | 'ended'
  started_at: string | null
  updated_at: string
  current: string
  current_since: string | null
  definition_state: 'ok' | 'changed' | 'missing'
  states: StateInfo[]
}

export type Snapshot = { runs: RunInfo[]; error: string | null }

export type RowTone =
  | 'header'
  | 'current'
  | 'gate'
  | 'done'
  | 'skipped'
  | 'plain'
  | 'note'

export type Row = {
  text: string
  tone: RowTone
  // Wraps instead of being cut at the pane's edge.
  wrap?: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'deskil-panel': {
      snapshot: Shaped<Snapshot>
      dismissedIn: string | null
      now: number
    }
  }
}
