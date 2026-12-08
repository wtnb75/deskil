import { expect, mock, test } from 'claude-code/testing'
import type { Plugin } from 'claude-code/testing'
import type { On } from 'claude-code'

import { CANNOT_RUN } from '../hooks/model'
import type { RunInfo } from '../types'

const PANE = {
  plugin: 'deskil-panel',
  component: 'Pane',
  requestId: 'deskil-panel',
  surface: 'terminal',
  props: {
    title: 'deskil flow',
    isFocused: false,
    bodyColumns: 40,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const RUN: RunInfo = {
  run_id: 'r1',
  definition: '/w/impl/flow.toml',
  name: 'impl',
  status: 'running',
  started_at: '1970-01-01T00:00:00.000+00:00',
  updated_at: '1970-01-01T00:00:00.000+00:00',
  current: 'verify',
  current_since: '1970-01-01T00:00:00.000+00:00',
  definition_state: 'ok',
  states: [
    {
      id: 'verify',
      group: null,
      visits: 1,
      max_visits: null,
      gate: false,
      end: false,
      next: [],
    },
  ],
}

const printed = (runs: RunInfo[]) => ({
  exitCode: 0,
  stdout: JSON.stringify({ schema: 1, runs }),
  stderr: '',
})

const BASH_RESULT = { result: { stdout: 'out', stderr: '' } }

// 'held': `process.run` answers only when the test says so, in any order.
type Answer = ReturnType<typeof printed> | 'cannot start' | 'held'

// The hooks beneath the plugin stand for the engine; `seen` records the calls.
function engine(
  on: On,
  answer: Answer = printed([RUN]),
  stored?: string,
) {
  const seen = {
    run: [] as string[][],
    opened: [] as unknown[],
    dismissed: [] as unknown[],
    session: 's1',
    stored,
    answer,
    held: [] as ((runs: RunInfo[]) => void)[],
  }
  const clock = mock.clock(on)
  on('process.run', async (_, e) => {
    seen.run.push([...e.argv])
    if (seen.answer === 'cannot start') return { deny: 'ENOENT' }
    const answered =
      seen.answer === 'held'
        ? printed(await new Promise<RunInfo[]>(resolve => seen.held.push(resolve)))
        : seen.answer

    return {
      value: {
        ...answered,
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
  on('session.id', () => ({ value: seen.session }))
  on('session.cwd', () => ({ value: '/w' }))
  on('command.register', () => ({ value: { command: 'deskil-panel' } }))
  on('ui.open', (_, e) => {
    seen.opened.push(e)

    return { value: { isPlaced: true } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('tool.call', () => BASH_RESULT)
  // `stored` stands for a dismissal written before; the next write drops it.
  on('state.get', { key: 'dismissedIn' }, (_, e, next) =>
    seen.stored === undefined
      ? next(e)
      : { value: { value: seen.stored, version: 0 } },
  )
  on('state.set', { key: 'dismissedIn' }, (_, e, next) => {
    seen.dismissed.push(e.value)
    seen.stored = undefined

    return next(e)
  })

  return { seen, clock }
}

const TYPED = {
  command: 'deskil-panel',
  args: '',
  origin: { kind: 'composer' },
  presentation: { isFullscreen: true, columns: 200 },
} as const

const OPENED = { id: 'deskil-panel', title: 'deskil flow', columns: 40 }

const START = { cwd: '/w', surface: 'terminal', isInteractive: true } as const
const NEXT = { tool: 'Bash', command: 'deskil flow next r1 --result pass' } as const

test('a run found at session start opens the pane and draws it', async ($, on) => {
  const { seen, clock } = engine(on)
  await $.session.start(START)
  await clock.advance(0)

  expect(seen.run).toEqual([
    ['deskil', 'flow', 'progress', '--session', 's1', '--json'],
  ])
  expect(seen.opened).toEqual([OPENED])
  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ type: 'Text', text: /▶ verify/ })).toBeDefined()
  await ui.unmount()
})

test('the shown time moves while the run is running', async ($, on) => {
  const { clock } = engine(on)
  await $.session.start(START)
  await clock.advance(0)
  await clock.advance(120_000)

  const ui = await $.ui.mount(PANE)
  const header = await ui.find({ type: 'Text', text: /^impl/ })
  expect(header?.text).toBe('impl  running  2m')
  await ui.unmount()
})

test('no runs: no pane is opened', async ($, on) => {
  const { seen, clock } = engine(on, printed([]))
  await $.session.start(START)
  await clock.advance(0)

  expect(seen.opened).toEqual([])
})

test('deskil flow next refreshes, other commands do not', async ($, on) => {
  const { seen, clock } = engine(on)
  await $.tool.call(NEXT)
  await clock.advance(0)
  expect(seen.run.length).toBe(1)
  await $.tool.call({ tool: 'Bash', command: 'ls' })
  await $.tool.call({ tool: 'Bash', command: 'deskil flow status r1' })
  await clock.advance(0)
  expect(seen.run.length).toBe(1)
  await $.tool.call({ tool: 'Bash', command: 'deskil  flow  start f.toml' })
  await clock.advance(0)
  expect(seen.run.length).toBe(2)
})

test('a failing deskil leaves the Bash result unchanged', async ($, on) => {
  const { seen, clock } = engine(on, 'cannot start')
  const ran = await $.tool.call(NEXT)
  await clock.advance(0)

  expect(ran).toMatchObject(BASH_RESULT)
  expect(seen.opened.length).toBe(1)
  const ui = await $.ui.mount(PANE)
  expect((await ui.find({ type: 'Text' }))?.text).toBe(CANNOT_RUN)
  await ui.unmount()
})

const OLD = {
  exitCode: 2,
  stdout: '',
  stderr: "deskil flow: error: argument command: invalid choice: 'progress'",
}

test('an old deskil opens the pane with the upgrade hint after a flow command', async ($, on) => {
  const { seen, clock } = engine(on, OLD)
  await $.tool.call(NEXT)
  await clock.advance(0)

  expect(seen.opened.length).toBe(1)
  const ui = await $.ui.mount(PANE)
  const hint = await ui.find({ type: 'Text' })
  expect(hint?.text).toBe(
    'deskil is too old for this panel. Run: uv tool upgrade deskil',
  )
  // Wider than the pane: cut off, the command could not be read.
  expect(hint?.props.wrap).toBe('wrap')
  await ui.unmount()
})

test('the same failure at session start opens nothing', async ($, on) => {
  const { seen, clock } = engine(on, OLD)
  await $.session.start(START)
  await clock.advance(0)

  expect(seen.run.length).toBe(1)
  expect(seen.opened).toEqual([])
})

test('the command opens the pane', async ($, on) => {
  const { seen } = engine(on, printed([]))
  const answered = await $.command.run(TYPED)

  expect(answered).toMatchObject({ text: 'Flow panel opened.' })
  expect(seen.opened).toEqual([OPENED])
  expect(seen.run.length).toBe(1)
})

test('a person-dismissed pane is not reopened until the command', async ($, on) => {
  const { seen, clock } = engine(on, printed([RUN]), 's1')
  await $.session.start(START)
  await $.tool.call(NEXT)
  await clock.advance(0)
  expect(seen.run.length).toBe(2)
  expect(seen.opened).toEqual([])

  await $.command.run(TYPED)
  expect(seen.opened.length).toBe(1)
  expect(seen.dismissed).toEqual([null])
})

test('dismissal belongs to its session', async ($, on) => {
  const { seen, clock } = engine(on, printed([RUN]), 'old')
  await $.session.start(START)
  await clock.advance(0)

  expect(seen.opened.length).toBe(1)
})

// `/clear` and a resume bind another session and raise no `session.start`.
test('another session is fetched on the next tick, once', async ($, on) => {
  const { seen, clock } = engine(on, printed([]))
  await $.session.start(START)
  await clock.advance(30_000)
  expect(seen.run.length).toBe(1)

  seen.session = 's2'
  seen.answer = printed([RUN])
  await clock.advance(30_000)

  expect(seen.run.slice(1)).toEqual([
    ['deskil', 'flow', 'progress', '--session', 's2', '--json'],
  ])
  expect(seen.opened).toEqual([OPENED])
})

// Another plugin's command, to raise `ui.close` on the pane.
const CLOSER: Plugin = {
  name: 'closer',
  register(on) {
    on('command.run', { command: 'closer' }, async $ => {
      await $.ui.close({ id: 'deskil-panel' })

      return { text: 'closed' }
    })
  },
}

test('a close goes through when saving the dismissal fails', { plugins: [CLOSER] }, async ($, on) => {
  const closed: string[] = []
  on('session.id', () => ({ deny: 'unavailable' }))
  on('ui.close', (_, e) => {
    closed.push(e.id)

    return { value: undefined }
  })
  await $.command.run({ ...TYPED, command: 'closer' })

  expect(closed).toEqual(['deskil-panel'])
})

test('an older fetch that ends last does not replace a newer one', async ($, on) => {
  const { seen, clock } = engine(on, 'held')
  await $.tool.call(NEXT)
  await $.tool.call(NEXT)
  await clock.settle()
  expect(seen.held.length).toBe(2)

  seen.held[1]?.([{ ...RUN, current: 'newer' }])
  await clock.settle()
  seen.held[0]?.([{ ...RUN, current: 'older' }])
  await clock.settle()

  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ type: 'Text', text: /▶ newer/ })).toBeDefined()
  await ui.unmount()
})

test('an older fetch is shown while a newer one is still running', async ($, on) => {
  const { seen, clock } = engine(on, 'held')
  await $.tool.call(NEXT)
  await $.tool.call(NEXT)
  await clock.settle()

  seen.held[0]?.([{ ...RUN, current: 'older' }])
  await clock.settle()

  const ui = await $.ui.mount(PANE)
  expect(await ui.find({ type: 'Text', text: /▶ older/ })).toBeDefined()
  await ui.unmount()
})
