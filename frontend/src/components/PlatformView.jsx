// Platform panel: cache, routing, rollout (live canary demo) and the latest saved eval/bench results.
// Everything except the canary demo is read from one static JSON file built from docs/results/.
// Every figure is labelled simulated: nothing here is a real-model or real-traffic measurement.
import { useEffect, useState } from 'react'
import { getPlatformSummary, runCanary } from '../api.js'

const pct = (x, d = 0) => (x == null ? 'n/a' : `${(x * 100).toFixed(d)}%`)

// The colour follows the VALUE (red only when most runs failed), never the column it sits in.
function Bar({ value }) {
  const tone = (value || 0) < 0.5 ? 'bad' : ''
  return <span className="bar" role="img" aria-label={pct(value, 1)}><i className={tone} style={{ width: `${Math.max(1, (value || 0) * 100)}%` }} /></span>
}

export function BenchTable({ bench }) {
  return (
    <table className="recent fixed">
      <thead><tr><th>simulated fault</th><th>protections off</th><th>protections on</th></tr></thead>
      <tbody>
        {Object.entries(bench.scenarios).map(([s, v]) => (
          <tr key={s}><td className="mono">{s}</td>
            <td><Bar value={v.off} /> <span className="num">{pct(v.off, 1)}</span></td>
            <td><Bar value={v.on} /> <span className="num">{pct(v.on, 1)}</span></td></tr>
        ))}
      </tbody>
    </table>
  )
}

export function RoutingTable({ routing }) {
  return (
    <table className="recent fixed">
      <thead><tr><th>mode</th><th>pass</th><th>cost (tier-equiv. USD)</th><th>strong share</th></tr></thead>
      <tbody>
        {routing.rows.map((r) => (
          <tr key={r.mode}><td className="mono">{r.mode}</td><td>{pct(r.pass_rate)}</td>
            <td className="num">{r.cost_usd.toFixed(6)}</td><td>{pct(r.strong_share)}</td></tr>
        ))}
      </tbody>
    </table>
  )
}

export function CacheTable({ cache }) {
  return (
    <div className="two">
      {Object.entries(cache.embedders).map(([name, rows]) => (
        <div key={name}>
          <p className="label">{name}</p>
          <table className="recent">
            <thead><tr><th>threshold</th><th>recall</th><th>wrong hits</th></tr></thead>
            <tbody>{rows.filter((r) => [0.8, 0.9, 0.95].includes(r.threshold)).map((r) => (
              <tr key={r.threshold}><td className="num">{r.threshold}</td><td>{pct(r.recall)}</td>
                <td className={r.wrong_hit_rate > 0.1 ? 'warn' : ''}>{pct(r.wrong_hit_rate)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

export function CanaryTimeline({ run }) {
  const cells = run.timeline
  return (
    <div>
      <div className="canary" role="img" aria-label="each cell is one request, coloured by prompt variant">
        {cells.map((c) => (
          <i key={c.i} className={`${c.variant === 'v2' ? (c.guardrail.includes('json') ? 'bad' : 'cand') : 'stab'} ${c.i === run.rolled_back_after_request ? 'cut' : ''}`}
            title={`#${c.i} ${c.variant} ${c.guardrail}`} />
        ))}
      </div>
      <p className="small dim">
        <span className="chip good">v1 stable</span> <span className="chip badc">v2 candidate (answered with invalid JSON)</span>{' '}
        {run.rolled_back_after_request
          ? <>rolled back after request <b>{run.rolled_back_after_request}</b>: {run.rollout.reason}</>
          : 'no rollback'}
      </p>
    </div>
  )
}

export default function PlatformView() {
  const [data, setData] = useState(null)
  const [err, setErr] = useState('')
  const [canary, setCanary] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { getPlatformSummary().then(setData).catch(() => setErr('Summary file not found. Run scripts/build_platform_summary.py.')) }, [])

  async function go() {
    setBusy(true)
    const r = await runCanary()
    setBusy(false)
    if (r.status === 200) setCanary(r.data); else setErr(r.status === 429 ? 'Rate limited, try again shortly.' : 'Canary demo failed.')
  }

  if (err && !data) return <p className="notice small">{err}</p>
  if (!data) return <p className="dim small">loading…</p>
  const ev = data.eval.overall
  return (
    <div className="platform">
      <p className="notice small">{data.note}</p>
      <div className="grid2">
        <section className="panel"><h2>agent bench <span className="dim">simulated · {data.bench.tasks} tasks × {data.bench.repeats} repeats</span></h2>
          <BenchTable bench={data.bench} />
          <p className="small dim">With an output contract the gateway fails over from a provider that answers 200 with junk (bad_json); it cannot judge valid-but-wrong JSON.</p></section>
        <section className="panel"><h2>latest eval <span className="dim">synthetic replay</span></h2>
          <p className="big">{pct(ev.pass_rate, 1)} <span className="dim small">95% CI {pct(ev.ci95[0])}–{pct(ev.ci95[1])} · n={ev.n}</span></p>
          <p className="small dim">{data.eval.label}. The regression gate demo: a deliberately worse prompt scored {pct(data.eval.regression_gate_demo.worse_variant_overall.pass_rate, 1)} and fails the gate.</p>
          <p className="label">guardrails (58 hand-written prompts)</p>
          <ul className="small">{Object.entries(data.guardrails.groups).map(([k, v]) => <li key={k}><span className="mono">{k}</span>: {v.flagged}/{v.n} flagged</li>)}</ul></section>
      </div>
      <section className="panel"><h2>cost-aware routing <span className="dim">synthetic tiers · held-out {data.routing.rows[0].n} items</span></h2>
        <RoutingTable routing={data.routing} />
        <p className="small dim">Assumed accuracies: cheap {pct(data.routing.assumptions.cheap_ok_easy)} easy / {pct(data.routing.assumptions.cheap_ok_hard)} hard, strong {pct(data.routing.assumptions.strong_ok)}. Invented, not measured. Prices are config placeholders.</p></section>
      <section className="panel"><h2>semantic cache <span className="dim">60 hand-written pairs</span></h2>
        <CacheTable cache={data.cache} />
        <p className="small dim">A wrong hit serves a confident wrong answer with no error. Semantic caching is off by default.</p></section>
      <section className="panel"><h2>prompt canary <span className="dim">live · simulated · mock</span></h2>
        <button className="btn primary" onClick={go} disabled={busy}>{busy ? 'running…' : 'run bad-prompt canary'}</button>
        {canary ? <CanaryTimeline run={canary} /> : <p className="small dim">Sends 120 requests, half to a deliberately bad prompt v2, and watches the automatic rollback.</p>}</section>
      <section className="panel"><h2>fault experiments <span className="dim">git {data.experiments.git_sha}</span></h2>
        <ul className="small">{Object.entries(data.experiments.verdicts).map(([k, v]) =>
          <li key={k}>{v.title}: <b className={v.verdict === 'matched' ? 'okc' : 'warn'}>{v.verdict}</b></li>)}</ul></section>
    </div>
  )
}
