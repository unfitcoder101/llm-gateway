import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { BenchTable, CacheTable, CanaryTimeline, RoutingTable } from './PlatformView.jsx'

describe('platform panel', () => {
  it('renders bench rows with off/on rates', () => {
    const html = renderToStaticMarkup(<BenchTable bench={{ scenarios: { provider_down: { off: 0, on: 0.986 } } }} />)
    expect(html).toContain('provider_down'); expect(html).toContain('98.6%'); expect(html).toContain('0.0%')
  })
  it('colours a bar by its value, not by its column: a high rate is never red', () => {
    const html = renderToStaticMarkup(<BenchTable bench={{ scenarios: { none: { off: 0.986, on: 0.986 }, down: { off: 0, on: 0.986 } } }} />)
    expect(html.match(/class="bad"/g)).toHaveLength(1) // only the 0% bar
  })
  it('platform tables are not the request-id table, so the mobile rule that hides its first column cannot hide scenario names', () => {
    const html = renderToStaticMarkup(<BenchTable bench={{ scenarios: { none: { off: 1, on: 1 } } }} />)
    expect(html).not.toContain('requests')
  })
  it('renders routing rows and flags high wrong-hit rates', () => {
    expect(renderToStaticMarkup(<RoutingTable routing={{ rows: [{ mode: 'always-cheap', pass_rate: 0.69, cost_usd: 0.000097, strong_share: 0 }] }} />)).toContain('always-cheap')
    const html = renderToStaticMarkup(<CacheTable cache={{ embedders: { x: [{ threshold: 0.9, recall: 0.8, wrong_hit_rate: 0.13 }] } }} />)
    expect(html).toContain('warn')
  })
  it('marks where the canary was rolled back', () => {
    const run = { rolled_back_after_request: 2, rollout: { reason: 'worse' }, timeline: [
      { i: 1, variant: 'v1', guardrail: 'pass' }, { i: 2, variant: 'v2', guardrail: 'flagged:json:invalid_json' }] }
    const html = renderToStaticMarkup(<CanaryTimeline run={run} />)
    expect(html).toContain('cut'); expect(html).toContain('rolled back after request')
  })
})
