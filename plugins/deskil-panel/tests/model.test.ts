import { expect, test } from 'claude-code/testing'

import {
  dismissedAfterClose,
  formatElapsed,
  paneRows,
  readProgress,
  shouldAutoOpen,
} from '../hooks/model'
import type { Row, RunInfo, StateInfo } from '../types'

const T0 = Date.parse('2026-12-06T10:00:00.000+00:00')
const at = (minutes: number) => new Date(T0 + minutes * 60_000).toISOString()
const NOW = T0 + 12 * 60_000

const st = (id: string, over: Partial<StateInfo> = {}): StateInfo => ({
  id,
  group: null,
  visits: 0,
  max_visits: null,
  gate: false,
  end: false,
  next: [],
  ...over,
})

const run = (over: Partial<RunInfo> = {}): RunInfo => ({
  run_id: 'r1',
  definition: '/x/impl/flow.toml',
  name: 'impl',
  status: 'running',
  started_at: at(0),
  updated_at: at(10),
  current: 'b',
  current_since: at(9),
  definition_state: 'ok',
  states: [st('a', { visits: 1 }), st('b', { visits: 1 })],
  ...over,
})

const rows = (runs: RunInfo[], bodyRows = 100, now = NOW): Row[] =>
  paneRows({ runs, error: null }, now, bodyRows)
const texts = (list: Row[]) => list.map(row => row.text)

test('marks, counts and next steps', () => {
  const states = [
    st('a', { visits: 1, max_visits: 3 }),
    st('skip'),
    st('b', {
      visits: 2,
      max_visits: 3,
      next: [
        { label: 'pass', goto: 'c' },
        { label: 'fail', goto: 'a' },
      ],
    }),
    st('a2', { visits: 1 }),
    st('c'),
  ]
  expect(texts(rows([run({ states })]))).toEqual([
    'impl  running  12m',
    '✓ a',
    '· skip',
    '▶ b ×2/3  3m',
    '    pass → c',
    '    fail → a',
    '✓ a2',
    '  c',
  ])
})

test('time spent is the total over visits; a gate shows it as a wait', () => {
  const states = [
    st('a', { visits: 1, spent: 125 }),
    st('ask', { visits: 1, gate: true, spent: 240 }),
    st('b', { visits: 2, spent: 60 }),
    st('c', { visits: 2, spent: 3700 }),
    st('d'),
  ]
  expect(texts(rows([run({ states, current: 'b' })]))).toEqual([
    'impl  running  12m',
    '✓ a  2m',
    '✓ ask  wait 4m',
    '▶ b ×2  4m',
    '✓ c ×2  1h01m',
    '  d',
  ])
})

test('a goto-only step has an arrow without a label, a count without a limit', () => {
  const states = [st('b', { visits: 4, next: [{ label: null, goto: 'a' }] })]
  expect(texts(rows([run({ states, started_at: null })]))).toEqual([
    'impl  running',
    '▶ b ×4  3m',
    '    → a',
  ])
})

test('a group without the current or a visited state is one line', () => {
  const states = [
    st('b', { visits: 1 }),
    st('decide__x', { group: 'decide' }),
    st('decide__y', { group: 'decide' }),
    st('z'),
  ]
  expect(texts(rows([run({ states })])).slice(1)).toEqual([
    '▶ b  3m',
    '▸ decide (collapsed)',
    '  z',
  ])
})

test('a group with a visited state is expanded', () => {
  const states = [
    st('decide__x', { group: 'decide', visits: 1 }),
    st('decide__y', { group: 'decide' }),
    st('b', { visits: 1 }),
  ]
  expect(texts(rows([run({ states })])).slice(1)).toEqual([
    '✓ decide__x',
    '· decide__y',
    '▶ b  3m',
  ])
})

test('only the first and the reached end states are listed', () => {
  const states = [
    st('b', { visits: 1 }),
    st('e1', { end: true }),
    st('e2', { end: true }),
    st('e3', { end: true, visits: 1 }),
    st('e4', { end: true }),
  ]
  expect(texts(rows([run({ states })])).slice(1)).toEqual([
    '▶ b  3m',
    '  e1',
    '✓ e3',
    '▸ other ends: 2',
  ])
})

test('a gate waits for approval only while running', () => {
  const states = [st('b', { visits: 1, gate: true })]
  const waiting = rows([run({ states })])[1]
  expect(waiting).toEqual({
    text: '▶ b  3m  waiting for approval',
    tone: 'gate',
  })
  const ended = rows([run({ states, status: 'ended' })])[1]
  expect(ended?.text).toBe('▶ b  1m')
  expect(ended?.tone).toBe('current')
})

test('an ended run shows frozen times', () => {
  const ended = [run({ status: 'ended' })]
  expect(texts(rows(ended, 100, NOW))).toEqual(
    texts(rows(ended, 100, NOW + 3_600_000)),
  )
  expect(rows(ended)[0]?.text).toBe('impl  ended  10m')
})

test('the running run wins over a newer ended one, other running runs are listed', () => {
  const list = texts(
    rows([
      run({ name: 'done', status: 'ended' }),
      run({ name: 'impl' }),
      run({ name: 'prio', current: 'rank' }),
    ]),
  )
  expect(list[0]).toBe('impl  running  12m')
  expect(list.at(-1)).toBe('also running: prio — rank')
  expect(list.some(text => text.startsWith('done'))).toBe(false)
})

test('without a running run the first one is shown', () => {
  const list = rows([
    run({ name: 'newest', status: 'ended' }),
    run({ name: 'older', status: 'ended' }),
  ])
  expect(list[0]?.text).toBe('newest  ended  10m')
})

test('missing definition shows the current state and the note', () => {
  const list = texts(rows([run({ definition_state: 'missing', states: [] })]))
  expect(list).toEqual(['impl  running  12m', 'definition not found', '▶ b  3m'])
})

test('changed definition without the current state puts it first', () => {
  const list = texts(
    rows([
      run({
        definition_state: 'changed',
        current: 'old_state',
        states: [st('a'), st('c')],
      }),
    ]),
  )
  expect(list).toEqual([
    'impl  running  12m',
    'definition changed since the run started',
    '▶ old_state (not in the definition)',
    '  a',
    '  c',
  ])
})

test('no runs', () => {
  expect(texts(rows([]))).toEqual(['No flow runs in this session.'])
})

test('an error is a single row', () => {
  expect(paneRows({ runs: [], error: 'boom' }, NOW, 10)).toEqual([
    { text: 'boom', tone: 'note', wrap: true },
  ])
})

test('a short pane keeps the current state', () => {
  const states = Array.from({ length: 40 }, (_, i) =>
    st(`s${i}`, { visits: i <= 30 ? 1 : 0 }),
  )
  const long = [run({ states, current: 's30' })]
  for (const bodyRows of [1, 2, 3, 10]) {
    const list = texts(rows(long, bodyRows))
    expect(list.some(text => text.startsWith('▶ s30'))).toBe(true)
  }
  for (const current of ['s0', 's1', 's30', 's38', 's39']) {
    const list = texts(rows([run({ states, current })], 10))
    expect(list.length).toBe(10)
    expect(list.some(text => text.startsWith(`▶ ${current}`))).toBe(true)
    let total = 0
    for (const text of list.slice(1)) {
      const omitted = /^… (\d+) more (above|below)$/.exec(text)
      total += omitted ? Number(omitted[1]) : 1
    }
    expect(total).toBe(40)
  }
})

test('the current state is within the first rows of a very low pane', () => {
  const states = [st('a', { visits: 1 }), st('b', { visits: 1 }), st('c')]
  const cases: Partial<RunInfo>[] = [
    { states },
    { states, definition_state: 'changed' },
    { states: [], definition_state: 'missing' },
  ]
  for (const over of cases) {
    for (const bodyRows of [1, 2, 3]) {
      const seen = texts(rows([run(over)], bodyRows)).slice(0, bodyRows)
      expect(seen.some(text => text.startsWith('▶ b'))).toBe(true)
    }
  }
})

test('elapsed format', () => {
  expect(formatElapsed(45_000)).toBe('45s')
  expect(formatElapsed(720_000)).toBe('12m')
  expect(formatElapsed(7_500_000)).toBe('2h05m')
  expect(formatElapsed(-5)).toBe('0s')
})

test('readProgress classifies failures', () => {
  const unreadable = 'Cannot read deskil output. Run: uv tool upgrade deskil'
  expect(
    readProgress(2, '', "error: argument command: invalid choice: 'progress'"),
  ).toEqual({
    runs: [],
    error: 'deskil is too old for this panel. Run: uv tool upgrade deskil',
  })
  expect(readProgress(1, '', 'trace\nerror: broken\n').error).toBe(
    'deskil flow progress failed: error: broken. Run: uv tool upgrade deskil',
  )
  expect(readProgress(0, 'not json', '').error).toBe(unreadable)
  expect(readProgress(0, '{"schema": 0, "runs": []}', '').error).toBe(unreadable)
  expect(readProgress(0, '{"schema": "2", "runs": []}', '').error).toBe(unreadable)
  expect(readProgress(0, '{"schema": 1}', '').error).toBe(unreadable)
  expect(readProgress(0, 'null', '').error).toBe(unreadable)
  const good = JSON.stringify({ schema: 1, runs: [run()] })
  expect(readProgress(0, good, '')).toEqual({ runs: [run()], error: null })
})

test('auto open and dismissal', () => {
  const one = { runs: [run()], error: null }
  const none = { runs: [], error: null }
  const failed = { runs: [], error: 'boom' }
  expect(shouldAutoOpen(one, 'start', 's', null, null)).toBe(true)
  expect(shouldAutoOpen(one, 'start', 's', 's', null)).toBe(false)
  expect(shouldAutoOpen(one, 'start', 's', null, 's')).toBe(false)
  expect(shouldAutoOpen(one, 'start', 's', 'old', null)).toBe(true)
  expect(shouldAutoOpen(none, 'flow', 's', null, null)).toBe(false)
  expect(shouldAutoOpen(failed, 'start', 's', null, null)).toBe(false)
  expect(shouldAutoOpen(failed, 'flow', 's', null, null)).toBe(true)
  expect(shouldAutoOpen(failed, 'flow', 's', 's', null)).toBe(false)
  expect(dismissedAfterClose('person', 's', null)).toBe('s')
  expect(dismissedAfterClose('unload', 's', null)).toBe(null)
  expect(dismissedAfterClose('plugin', 's', 'old')).toBe('old')
})

test('a newer schema asks to update the plugin', () => {
  const outdated =
    'This panel is older than deskil. Run: claude plugin update deskil-panel@deskil (then restart)'
  expect(readProgress(0, '{"schema": 2, "runs": []}', '').error).toBe(outdated)
  // A newer schema may have reshaped everything else.
  expect(readProgress(0, '{"schema": 3}', '').error).toBe(outdated)
})
