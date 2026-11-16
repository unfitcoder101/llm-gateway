// Countdowns that keep ticking between /status polls.
// The server says "30 s left" at fetch time; we subtract the time since then locally.

export function secondsLeft(totalS, sinceMs, nowMs) {
  if (!totalS) return 0
  return Math.max(0, Math.ceil(totalS - (nowMs - sinceMs) / 1000))
}

// How to show a provider's breaker: label, colour tone, and a short detail line.
export function breakerView(provider, fetchedAtMs, nowMs) {
  if (provider.breaker === 'open') {
    const left = secondsLeft(provider.cooldown_left_s, fetchedAtMs, nowMs)
    return { label: 'OPEN', tone: 'bad', detail: left > 0 ? `half-open in ${left}s` : 'probe on next request' }
  }
  if (provider.breaker === 'half_open') return { label: 'HALF-OPEN', tone: 'warn', detail: 'probing' }
  return { label: 'CLOSED', tone: 'ok', detail: 'passing traffic' }
}
