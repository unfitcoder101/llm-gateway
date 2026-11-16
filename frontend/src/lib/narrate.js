// "What just happened": one plain-English sentence from the last few requests.
// Input is /status data: requests (newest first) and providers (breaker + chaos).
// Rules are checked from most to least important; the first match wins.

const WINDOW = 8
const FAIL = new Set(['server_error', 'timeout'])

export function times(n) {
  return n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`
}

function chaosNote(p) {
  return p && p.chaos && p.chaos !== 'ok' ? ` (simulated chaos: ${p.chaos})` : ''
}

export function whatJustHappened(requests, providers) {
  if (!requests || requests.length === 0) {
    return 'No traffic yet. Send a request, or flip a mock to "fail" and send a few.'
  }
  const byName = Object.fromEntries((providers || []).map((p) => [p.name, p]))
  const latest = requests[0]
  const recent = requests.slice(0, WINDOW)
  const attemptsOf = (r) => r.attempts || []

  // 1. The last request failed outright.
  const auth = attemptsOf(latest).find((a) => a.outcome === 'auth')
  if (auth) {
    return `${auth.provider} rejected the gateway's API key, so the gateway stopped instead of failing over (fix the key).`
  }
  if (latest.status === 503) {
    return 'Every provider failed or was skipped for the last request, so the gateway answered 503 (all providers down).'
  }

  // Count real failures per provider across the recent window.
  const failures = {}
  const kinds = {}
  for (const r of recent) {
    for (const a of attemptsOf(r)) {
      if (FAIL.has(a.outcome)) {
        failures[a.provider] = (failures[a.provider] || 0) + 1
        kinds[a.provider] = a.outcome
      }
    }
  }
  const served = latest.served_by

  // 2. A provider that failed has now tripped its breaker.
  for (const name of Object.keys(failures)) {
    const p = byName[name]
    if (p && p.breaker === 'open' && served && served !== name) {
      return `${name} failed ${times(failures[name])}${chaosNote(p)}, its breaker opened, and traffic moved to ${served}.`
    }
  }

  // 3. Breaker already open: requests skip it without calling it.
  const skipped = attemptsOf(latest).find((a) => a.outcome === 'skipped_breaker_open')
  if (skipped && served) {
    return `${skipped.provider}'s breaker is open, so requests skip it and go to ${served}. It gets a probe call once the cooldown ends.`
  }

  // 4. Failing, failing over, but not tripped yet / or recovered.
  for (const name of Object.keys(failures)) {
    const p = byName[name]
    if (served === name) {
      if (p && p.breaker === 'half_open') return `${name} is half-open: probe calls are testing whether it has recovered.`
      return `${name} is answering again: a probe call succeeded, its breaker closed, and traffic is back on ${name}.`
    }
    if (served) {
      const verb = kinds[name] === 'timeout' ? 'timed out' : 'failed'
      return `${name} ${verb} ${times(failures[name])}${chaosNote(p)}; the gateway retried, then failed over to ${served}. Its breaker is still ${p ? p.breaker.replace('_', '-') : 'closed'}.`
    }
  }

  // 5. Nothing went wrong.
  const servers = [...new Set(recent.map((r) => r.served_by).filter(Boolean))]
  if (servers.length === 1) return `All recent requests were served by ${servers[0]} with no failovers.`
  return `Recent requests were served by ${servers.join(', ')}.`
}
