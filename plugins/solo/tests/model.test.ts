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

test('nothing is saved without usable limits', () => {
  expect(rateLimitsFile([], 0)).toBeNull()
  expect(rateLimitsFile(undefined, 0)).toBeNull()
  expect(rateLimitsFile([{ kind: 'x' } as never], 0)).toBeNull()
})
