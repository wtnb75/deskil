// Saves the rate limits of the session where `deskil solo loop` reads them, so
// that the status line need not be set up. `deskil solo statusline` still works.

import type { Register } from 'claude-code'

import { rateLimitsFile, rateLimitsPath } from './model'

export const register: Register = on => {
  on('session.measure', async ($, e, next) => {
    try {
      // The names are string literals: `claude plugin validate` reads them.
      const vars: Record<string, string | undefined> = {
        SOLO_CACHE_DIR: await $.env.get('SOLO_CACHE_DIR'),
        XDG_CACHE_HOME: await $.env.get('XDG_CACHE_HOME'),
        HOME: await $.env.get('HOME'),
      }
      const path = rateLimitsPath(name => vars[name])
      const now = await $.clock.now()
      let sessionId: string | null = null
      try {
        sessionId = (await $.session.id()) ?? null
      } catch {
        // Without the id the limits are still saved; the reader ignores the cost.
      }
      let previous: string | null = null
      try {
        if (path !== null) previous = await $.fs.read(path)
      } catch {
        // No file yet: there is nothing to keep.
      }
      const text = rateLimitsFile(
        e.rateLimits,
        now,
        e.cost,
        sessionId ?? undefined,
        previous,
      )
      if (path !== null && text !== null) await $.fs.write(path, text)
    } catch {
      // Saving is never worth failing the session.
    }

    return next(e)
  })
}
