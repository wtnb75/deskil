import { expect, test } from 'claude-code/testing'

import { rateLimitsFile, rateLimitsPath } from '../hooks/model'

const envOf = (vars: Record<string, string>) => (name: string) => vars[name]

test('the path follows SOLO_CACHE_DIR first', () => {
  const env = envOf({ SOLO_CACHE_DIR: '/s', XDG_CACHE_HOME: '/x', HOME: '/h' })
  expect(rateLimitsPath(env)).toBe('/s/rate-limits.json')
})

test('the path then follows XDG_CACHE_HOME', () => {
  const env = envOf({ XDG_CACHE_HOME: '/x', HOME: '/h' })
  expect(rateLimitsPath(env)).toBe('/x/deskil/solo/rate-limits.json')
})

test('the path falls back to HOME/.cache', () => {
  expect(rateLimitsPath(envOf({ HOME: '/h' }))).toBe(
    '/h/.cache/deskil/solo/rate-limits.json',
  )
})

test('no path without any of them', () => {
  expect(rateLimitsPath(envOf({}))).toBeNull()
})

test('rate limits become the statusline format', () => {
  const text = rateLimitsFile(
    [
      { kind: 'five_hour', percentUsed: 33, resetsAt: '2026-12-13T15:20:00.000Z' },
      { kind: 'seven_day', percentUsed: 10, resetsAt: null },
    ],
    1_700_000_000_000,
  )
  expect(JSON.parse(text as string)).toEqual({
    saved_at: 1_700_000_000,
    rate_limits: {
      five_hour: { used_percentage: 33 },
      seven_day: { used_percentage: 10 },
    },
  })
})

test('the estimated cost is saved with its time', () => {
  const limits = [{ kind: 'five_hour', percentUsed: 5 }]
  const text = rateLimitsFile(limits, 1_700_000_000_000, { usd: 12.5 })
  expect(JSON.parse(text as string)).toEqual({
    saved_at: 1_700_000_000,
    rate_limits: { five_hour: { used_percentage: 5 } },
    cost_usd: 12.5,
    cost_saved_at: 1_700_000_000,
  })
})

test('the session id is saved with the cost, and only with it', () => {
  const limits = [{ kind: 'five_hour', percentUsed: 5 }]
  const text = rateLimitsFile(limits, 1_000, { usd: 1 }, 'sess-1')
  expect(JSON.parse(text as string).session_id).toBe('sess-1')
  const none = rateLimitsFile(limits, 1_000, { usd: 1 })
  expect(JSON.parse(none as string)).not.toHaveProperty('session_id')
  const noCost = rateLimitsFile(limits, 1_000, undefined, 'sess-1')
  expect(JSON.parse(noCost as string)).not.toHaveProperty('session_id')
})

test('the cost is saved even without limits', () => {
  const text = rateLimitsFile(undefined, 2_000, { usd: 0 })
  expect(JSON.parse(text as string)).toEqual({
    saved_at: 2,
    rate_limits: {},
    cost_usd: 0,
    cost_saved_at: 2,
  })
})

test('no cost is saved when the session has none (no ledger)', () => {
  const limits = [{ kind: 'five_hour', percentUsed: 5 }]
  for (const cost of [undefined, null, {}, { usd: 'x' }, { usd: Number.NaN }]) {
    const text = rateLimitsFile(limits, 1_000, cost as never)
    expect(JSON.parse(text as string)).not.toHaveProperty('cost_usd')
  }
  expect(rateLimitsFile(undefined, 0, undefined)).toBeNull()
  expect(rateLimitsFile(undefined, 0, {} as never)).toBeNull()
})

test('nothing is saved without usable limits', () => {
  expect(rateLimitsFile([], 0)).toBeNull()
  expect(rateLimitsFile(undefined, 0)).toBeNull()
  expect(rateLimitsFile([{ kind: 'x' } as never], 0)).toBeNull()
})

const savedReading = JSON.stringify({
  saved_at: 100,
  rate_limits: { five_hour: { used_percentage: 85, resets_at: 999 } },
  cost_usd: 1,
  cost_saved_at: 100,
  session_id: 'old',
})

test('a cost without limits keeps the saved limits and their time', () => {
  for (const limits of [undefined, []]) {
    const text = rateLimitsFile(limits, 500_000, { usd: 3 }, 'sess-2', savedReading)
    expect(JSON.parse(text as string)).toEqual({
      saved_at: 100,
      rate_limits: { five_hour: { used_percentage: 85, resets_at: 999 } },
      cost_usd: 3,
      cost_saved_at: 500,
      session_id: 'sess-2',
    })
  }
})

test('the old session id is not kept for a cost without one', () => {
  const text = rateLimitsFile(undefined, 500_000, { usd: 3 }, undefined, savedReading)
  expect(JSON.parse(text as string)).not.toHaveProperty('session_id')
})

test('new limits replace the saved ones', () => {
  const limits = [{ kind: 'five_hour', percentUsed: 5 }]
  const text = rateLimitsFile(limits, 500_000, { usd: 3 }, 'sess-2', savedReading)
  const data = JSON.parse(text as string)
  expect(data.saved_at).toBe(500)
  expect(data.rate_limits).toEqual({ five_hour: { used_percentage: 5 } })
})

test('an unusable saved reading is not carried over', () => {
  for (const previous of [
    null,
    '',
    'not json',
    'null',
    '[]',
    '{"saved_at": 1, "rate_limits": {}}',
    '{"saved_at": 1, "rate_limits": []}',
    '{"saved_at": "1", "rate_limits": {"five_hour": {}}}',
  ]) {
    const text = rateLimitsFile(undefined, 2_000, { usd: 1 }, undefined, previous)
    expect(JSON.parse(text as string)).toEqual({
      saved_at: 2,
      rate_limits: {},
      cost_usd: 1,
      cost_saved_at: 2,
    })
  }
})
