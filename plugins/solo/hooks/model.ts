// Pure helpers of the rate limit saver: no `$`, so tests call them directly.
// The file is the one `deskil solo statusline` writes and `deskil solo loop` reads
// (see `rate_limits_path`, `read_remaining` and `read_cost` in shared/flow/solo_loop.py).

export type RateLimit = {
  kind: string
  percentUsed: number
  resetsAt?: string | null
}

/** The session's estimated cost (`cost` of `session.measure`); absent without a ledger. */
export type SessionCost = {
  usd: number
  hasUnknownPrice?: boolean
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

/** The limits of a saved file and their time, or null when it has none to keep. */
function savedLimits(
  text: string | null | undefined,
): { saved_at: number; rate_limits: object } | null {
  try {
    const { saved_at, rate_limits } = JSON.parse(text ?? '')
    if (typeof saved_at !== 'number' || typeof rate_limits !== 'object') return null
    if (rate_limits === null || Array.isArray(rate_limits)) return null
    if (Object.keys(rate_limits).length === 0) return null

    return { saved_at, rate_limits }
  } catch {
    return null
  }
}

/**
 * The text of `rate-limits.json`, or null when there is nothing to save.
 * `nowMs` is the time in milliseconds; the file keeps epoch seconds.
 * The cost (an estimate, not a bill) is saved only when the session has one.
 * `previous` is the text saved before: a cost without limits keeps its limits and their time,
 * so that the cost is updated without losing them or making them look new.
 */
export function rateLimitsFile(
  limits: readonly RateLimit[] | null | undefined,
  nowMs: number,
  cost?: SessionCost | null,
  sessionId?: string | null,
  previous?: string | null,
): string | null {
  const out: Record<string, { used_percentage: number }> = {}
  if (Array.isArray(limits)) {
    for (const limit of limits) {
      if (typeof limit?.kind !== 'string' || typeof limit.percentUsed !== 'number')
        continue
      out[limit.kind] = { used_percentage: limit.percentUsed }
    }
  }
  const usd = cost?.usd
  const hasCost = typeof usd === 'number' && Number.isFinite(usd)
  if (Object.keys(out).length === 0 && !hasCost) return null

  const savedAt = nowMs / 1000
  const kept = Object.keys(out).length === 0 ? savedLimits(previous) : null
  const record: Record<string, unknown> = kept ?? { saved_at: savedAt, rate_limits: out }
  if (hasCost) {
    record.cost_usd = usd
    record.cost_saved_at = savedAt
    // The cost is of this session only: the reader ignores it for another session.
    if (typeof sessionId === 'string' && sessionId) record.session_id = sessionId
  }

  return JSON.stringify(record)
}
