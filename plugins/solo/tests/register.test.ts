import { expect, test } from 'claude-code/testing'

import { register } from '../hooks/register'

type Handler = (
  $: unknown,
  e: unknown,
  next: (e: unknown) => unknown,
) => Promise<unknown>

// Runs the hook once with fakes and returns what it wrote (path -> text).
async function run(
  session: () => Promise<string>,
  saved?: string,
  limits: unknown[] = [{ kind: 'five_hour', percentUsed: 10, resetsAt: 'x' }],
): Promise<Record<string, string>> {
  let handler: Handler | undefined
  ;(register as unknown as (on: (n: string, h: Handler) => void) => void)(
    (_name, h) => {
      handler = h
    },
  )
  const written: Record<string, string> = {}
  const $ = {
    env: { get: async (n: string) => (n === 'SOLO_CACHE_DIR' ? '/c' : undefined) },
    clock: { now: async () => 1_000 },
    session: { id: session },
    fs: {
      read: async () => {
        if (saved === undefined) throw new Error('missing')
        return saved
      },
      write: async (p: string, t: string) => {
        written[p] = t
      },
    },
  }
  const e = {
    rateLimits: limits,
    cost: { usd: 2 },
  }
  await handler?.($, e, x => x)
  return written
}

test('the hook saves the session id with the cost', async () => {
  const written = await run(async () => 'sess-1')
  expect(JSON.parse(written['/c/rate-limits.json']!).session_id).toBe('sess-1')
})

test('the limits are still saved when the session id cannot be read', async () => {
  const written = await run(async () => {
    throw new Error('denied')
  })
  const data = JSON.parse(written['/c/rate-limits.json']!)
  expect(data.rate_limits.five_hour.used_percentage).toBe(10)
  expect(data).not.toHaveProperty('session_id')
})

test('a measurement without limits keeps the saved ones', async () => {
  const saved = JSON.stringify({
    saved_at: 0.5,
    rate_limits: { five_hour: { used_percentage: 85 } },
  })
  const written = await run(async () => 'sess-1', saved, [])
  const data = JSON.parse(written['/c/rate-limits.json']!)
  expect(data.saved_at).toBe(0.5)
  expect(data.rate_limits.five_hour.used_percentage).toBe(85)
  expect(data.cost_usd).toBe(2)
})
