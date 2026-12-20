// Polls /status on a timer, but stops while the browser tab is hidden.
// Why: every /status call costs the gateway a few Redis commands (docs/DEPLOY.md), and a tab left
// open in the background all day should not use up a free Redis plan.

export const DEFAULT_POLL_MS = 5000
export const MIN_POLL_MS = 1000 // a typo like 5 (ms) must not hammer the gateway

// VITE_POLL_MS is a string or undefined. Anything unusable falls back to the default.
export function pollIntervalFromEnv(raw) {
  const n = Number(raw)
  if (raw === undefined || raw === null || raw === '' || !Number.isFinite(n)) return DEFAULT_POLL_MS
  return Math.max(MIN_POLL_MS, Math.round(n))
}

// `doc` is the document (or a stand-in in tests): needs .hidden, addEventListener, removeEventListener.
// `fn` is async; the next poll is scheduled after it finishes, so slow responses never pile up.
export function createPoller({ fn, intervalMs, doc, setT = setTimeout, clearT = clearTimeout }) {
  let timer = null
  let running = false

  async function run() {
    clearT(timer)
    timer = null
    if (!running || doc.hidden) return // hidden: stay paused, the visibility handler restarts us
    try { await fn() } catch { /* fn reports its own errors; a failed poll must not stop the loop */ } finally {
      if (running && !doc.hidden) timer = setT(run, intervalMs)
    }
  }

  function onVisibility() {
    if (!running) return
    if (doc.hidden) { clearT(timer); timer = null } else run() // refresh at once when the tab comes back
  }

  return {
    start() {
      if (running) return
      running = true
      doc.addEventListener('visibilitychange', onVisibility)
      run()
    },
    stop() {
      running = false
      clearT(timer)
      timer = null
      doc.removeEventListener('visibilitychange', onVisibility)
    },
    pollNow() { return run() }, // e.g. right after the user sends a message
  }
}
