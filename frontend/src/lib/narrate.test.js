import { describe, expect, it } from 'vitest'
import { whatJustHappened, times } from './narrate.js'

// /status returns requests newest-first; helpers build them oldest-first for readability.
const req = (served, attempts, status = 200) => ({ served_by: served, status, attempts })
const att = (provider, outcome) => ({ provider, outcome })
const newestFirst = (...reqs) => reqs.reverse()
const prov = (name, breaker = 'closed', chaos = 'ok') => ({ name, breaker, chaos })

describe('times', () => {
  it('reads naturally', () => {
    expect(times(1)).toBe('once')
    expect(times(2)).toBe('twice')
    expect(times(5)).toBe('5 times')
  })
})

describe('whatJustHappened', () => {
  it('handles no traffic', () => {
    expect(whatJustHappened([], [])).toMatch(/No traffic yet/)
  })

  it('reports a healthy path', () => {
    const r = newestFirst(req('mock-a', [att('mock-a', 'ok')]), req('mock-a', [att('mock-a', 'ok')]))
    expect(whatJustHappened(r, [prov('mock-a'), prov('mock-b')]))
      .toBe('All recent requests were served by mock-a with no failovers.')
  })

  it('explains failure -> breaker open -> traffic moved', () => {
    const fail = req('mock-b', [att('mock-a', 'server_error'), att('mock-a', 'server_error'), att('mock-b', 'ok')])
    const r = newestFirst(fail, fail)
    const s = whatJustHappened(r, [prov('mock-a', 'open', 'fail'), prov('mock-b')])
    expect(s).toBe('mock-a failed 4 times (simulated chaos: fail), its breaker opened, and traffic moved to mock-b.')
  })

  it('explains skipping an open breaker', () => {
    const r = newestFirst(req('mock-b', [att('mock-a', 'skipped_breaker_open'), att('mock-b', 'ok')]))
    expect(whatJustHappened(r, [prov('mock-a', 'open'), prov('mock-b')]))
      .toMatch(/^mock-a's breaker is open, so requests skip it and go to mock-b\./)
  })

  it('explains failover without the breaker opening yet', () => {
    const r = newestFirst(req('mock-b', [att('mock-a', 'timeout'), att('mock-a', 'timeout'), att('mock-b', 'ok')]))
    expect(whatJustHappened(r, [prov('mock-a', 'closed', 'slow'), prov('mock-b')]))
      .toBe('mock-a timed out twice (simulated chaos: slow); the gateway retried, then failed over to mock-b. Its breaker is still closed.')
  })

  it('explains recovery', () => {
    const r = newestFirst(
      req('mock-b', [att('mock-a', 'server_error'), att('mock-a', 'server_error'), att('mock-b', 'ok')]),
      req('mock-a', [att('mock-a', 'ok')]),
    )
    expect(whatJustHappened(r, [prov('mock-a'), prov('mock-b')]))
      .toBe('mock-a is answering again: a probe call succeeded, its breaker closed, and traffic is back on mock-a.')
  })

  it('explains all providers down', () => {
    const r = newestFirst(req(null, [att('mock-a', 'server_error'), att('mock-b', 'server_error')], 503))
    expect(whatJustHappened(r, [prov('mock-a'), prov('mock-b')])).toMatch(/503/)
  })

  it('explains a provider auth error', () => {
    const r = newestFirst(req(null, [att('groq', 'auth')], 502))
    expect(whatJustHappened(r, [prov('groq')])).toMatch(/groq rejected the gateway's API key/)
  })
})
