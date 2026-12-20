import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { Diagnosis, Timeline, stepTone } from './RunsView.jsx'

const run = {
  passed: false, reason: 'out1.txt was not created', error: null,
  steps: [
    { step: 1, status: 200, served_by: 'mock-agent-b', latency_ms: 30, attempts: [{ provider: 'mock-agent-a', outcome: 'server_error' }, { provider: 'mock-agent-b', outcome: 'ok' }] },
    { step: 2, status: 503, served_by: null, latency_ms: 5, attempts: [{ provider: 'mock-agent-a', outcome: 'skipped_breaker_open' }] },
  ],
  diagnosis: {
    outcome: 'failed',
    first_observed_failure: { step: 2, kind: 'http_error', summary: 'step 2 returned HTTP 503 (all_providers_down)', evidence: { request_id: 'r2' } },
    inferred_causes: [{ cause: 'every available provider failed', step: 2, confidence: 'high', reasoning: 'none answered', status: 'inferred', confirmed: false }],
    recovered: [{ step: 1, summary: 'step 1: 1 provider attempt(s) failed but a later one answered (mock-agent-b)' }],
  },
}

describe('runs view', () => {
  it('classifies steps: healed vs failed vs ok', () => {
    expect(stepTone(run.steps[0])).toBe('healed')
    expect(stepTone(run.steps[1])).toBe('fail')
    expect(stepTone({ status: 200, attempts: [{ outcome: 'ok' }] })).toBe('ok')
  })
  it('flags the first failure and keeps fact and hypothesis apart', () => {
    const t = renderToStaticMarkup(<Timeline run={run} />)
    expect(t).toContain('first failure')
    const d = renderToStaticMarkup(<Diagnosis run={run} />)
    expect(d).toContain('observed failure (fact)')
    expect(d).toContain('inferred cause (hypothesis, not confirmed)')
    expect(d).toContain('high confidence')
    expect(d).toContain('recovered by the gateway')
    expect(d).toContain('needs_human_label')
  })
})
