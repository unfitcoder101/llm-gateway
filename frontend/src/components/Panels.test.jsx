// Render smoke test: the panels render real-shaped /status data without throwing,
// real providers are locked, and only mocks get chaos buttons.
import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { ProviderRow, StatusStrip, Timeline, providerColors } from './Panels.jsx'

const status = {
  state_backend: 'memory',
  usage: { requests_today: 7, daily_cap: 500, rate_limit_per_min: 30, rate_limit_left: 28 },
  config: { real_providers_enabled: false, breaker_open_s: 30 },
  providers: [
    { name: 'groq', kind: 'real', chaos: 'ok', breaker: 'closed', cooldown_left_s: 0, rate_limit_left_s: 0, window_failures: 0, window_size: 0 },
    { name: 'mock-a', kind: 'mock', chaos: 'fail', breaker: 'open', cooldown_left_s: 30, rate_limit_left_s: 0, window_failures: 0, window_size: 0 },
    { name: 'mock-b', kind: 'mock', chaos: 'ok', breaker: 'closed', cooldown_left_s: 0, rate_limit_left_s: 0, window_failures: 0, window_size: 4 },
  ],
  requests: [
    { request_id: 'r2', served_by: 'mock-b', status: 200, latency_ms: 51.1, failovers: 0,
      attempts: [{ provider: 'mock-a', outcome: 'skipped_breaker_open', latency_ms: 0 }, { provider: 'mock-b', outcome: 'ok', latency_ms: 51.1 }] },
    { request_id: 'r1', served_by: 'mock-b', status: 200, latency_ms: 420, failovers: 1,
      attempts: [{ provider: 'mock-a', outcome: 'server_error', latency_ms: 0 }, { provider: 'mock-b', outcome: 'ok', latency_ms: 50 }] },
  ],
}
const colors = providerColors(['groq', 'mock-a', 'mock-b'])

describe('panels render', () => {
  it('status strip shows backend, usage and mock-only mode', () => {
    const html = renderToStaticMarkup(<StatusStrip status={status} down={false} fetchedAt={0} now={0} />)
    expect(html).toContain('MEMORY')
    expect(html).toContain('7 / 500')
    expect(html).toContain('28 / 30')
    expect(html).toContain('mock-only demo')
  })

  it('provider row: countdown, lock on real, chaos only on mocks, gemini not configured', () => {
    const html = renderToStaticMarkup(
      <ProviderRow status={status} fetchedAt={0} now={10_000} colors={colors} onChaos={() => {}} busy={false} />)
    expect(html).toContain('half-open in 20s')
    expect(html).toContain('operator only')
    expect(html).toContain('not configured on this server') // gemini absent from /status
    expect(html).toContain('class="unconfigured"') // shown as one compact line, not a full empty card
    expect(html).toContain('aria-label="chaos for mock-a"')
    expect(html).not.toContain('aria-label="chaos for groq"')
    expect(html).toContain('fail (simulated)')
  })

  it('timeline marks the failover and draws one bar per request', () => {
    const html = renderToStaticMarkup(<Timeline requests={status.requests} colors={colors} />)
    expect((html.match(/<title>/g) || []).length).toBe(2)
    expect(html).toContain('1 failover(s)')
  })

  it('survives a gateway that has never answered', () => {
    expect(() => renderToStaticMarkup(<StatusStrip status={null} down={true} fetchedAt={0} now={0} />)).not.toThrow()
    expect(() => renderToStaticMarkup(<ProviderRow status={null} fetchedAt={0} now={0} colors={{}} onChaos={() => {}} />)).not.toThrow()
    expect(() => renderToStaticMarkup(<Timeline requests={undefined} colors={{}} />)).not.toThrow()
  })
})
