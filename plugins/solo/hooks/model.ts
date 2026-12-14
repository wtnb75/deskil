// Pure helpers of the rate limit saver: no `$`, so tests call them directly.
// The file is the one `deskil solo statusline` writes and `deskil solo loop` reads
// (see `rate_limits_path` and `read_remaining` in shared/flow/solo_loop.py).

export type RateLimit = {
  kind: string
  percentUsed: number
  resetsAt?: string | null
}

type Env = (name: string) => string | undefined

/** The directory rule of `rate_limits_path`: SOLO_CACHE_DIR, XDG_CACHE_HOME, then HOME/.cache. */
export function rateLimitsPath(env: Env): string | null {
  const solo = env('SOLO_CACHE_DIR')
  if (solo) return `${solo}/rate-limits.json`
  const xdg = env('XDG_CACHE_HOME')
  const base = xdg || (env('HOME') ? `${env('HOME')}/.cache` : null)

  return base === null ? null : `${base}/deskil/solo/rate-limits.json`
}

/**
 * The text of `rate-limits.json`, or null when there is nothing to save.
 * `nowMs` is the time in milliseconds; the file keeps epoch seconds.
 */
export function rateLimitsFile(
  limits: readonly RateLimit[] | null | undefined,
  nowMs: number,
): string | null {
  if (!Array.isArray(limits) || limits.length === 0) return null
  const out: Record<string, { used_percentage: number }> = {}
  for (const limit of limits) {
    if (typeof limit?.kind !== 'string' || typeof limit.percentUsed !== 'number')
      continue
    out[limit.kind] = { used_percentage: limit.percentUsed }
  }
  if (Object.keys(out).length === 0) return null

  return JSON.stringify({ saved_at: nowMs / 1000, rate_limits: out })
}
