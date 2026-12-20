// Agent runs view: pick a task and a simulated fault, run it through the gateway, then read the
// step timeline, the FIRST observed failure (a fact) and the inferred cause (a hypothesis, with a
// confidence and the evidence it rests on). Everything here is mock-only and simulated.
import { useEffect, useState } from 'react'
import { getDemoOptions, runDemo } from '../api.js'

const OK_OUTCOMES = new Set(['ok'])

export function stepTone(step) {
  if (step.status >= 400) return 'fail'
  if ((step.attempts || []).some((a) => !OK_OUTCOMES.has(a.outcome) && a.outcome !== 'hedge_cancelled')) return 'healed'
  if (step.error_type === 'stream_interrupted') return 'fail'
  return 'ok'
}

export function Timeline({ run }) {
  const first = run.diagnosis?.first_observed_failure
  return (
    <ol className="steps" aria-label="agent run step timeline">
      {run.steps.map((s) => {
        const tone = stepTone(s)
        const flagged = first && first.step === s.step
        return (
          <li key={s.step} className={`step ${tone} ${flagged ? 'flagged' : ''}`}>
            <span className="num n">step {s.step}</span>
            <span className="num">{s.status}</span>
            <span className="mono">{s.served_by || 'no provider'}</span>
            <span className="attempts">
              {(s.attempts || []).map((a, i) => (
                <i key={i} className={`chip ${a.outcome === 'ok' ? 'good' : a.outcome.startsWith('skipped') ? 'skip' : 'badc'}`}
                  title={`${a.provider}: ${a.outcome}`}>{a.provider.replace('mock-agent-', '')}:{a.outcome}</i>
              ))}
            </span>
            <span className="num dim">{s.latency_ms} ms</span>
            {flagged ? <b className="flag">first failure</b> : null}
          </li>
        )
      })}
    </ol>
  )
}

export function Diagnosis({ run }) {
  const d = run.diagnosis
  if (!d) return <p className="dim small">No trace.</p>
  const f = d.first_observed_failure
  return (
    <div className="diag">
      <p className="label">outcome</p>
      <p className={`outcome ${d.outcome}`}>{d.outcome.toUpperCase()}
        <span className="dim small"> {run.passed ? 'task verified correct' : `task failed: ${run.reason || run.error || ''}`}</span></p>
      {f ? (
        <section>
          <p className="label">observed failure (fact)</p>
          <p>{f.summary}</p>
          <pre className="evidence">{JSON.stringify(f.evidence, null, 1)}</pre>
        </section>
      ) : <p className="dim small">No failure was observed at any step.</p>}
      {d.inferred_causes.length ? (
        <section>
          <p className="label">inferred cause (hypothesis, not confirmed)</p>
          {d.inferred_causes.map((c, i) => (
            <div key={i} className="inferred">
              <p><span className={`conf ${c.confidence}`}>{c.confidence} confidence</span> {c.cause} <span className="dim small">at step {c.step}</span></p>
              <p className="dim small">{c.reasoning}</p>
            </div>
          ))}
        </section>
      ) : null}
      {d.recovered.length ? (
        <section>
          <p className="label">recovered by the gateway</p>
          <ul>{d.recovered.map((r, i) => <li key={i} className="small">{r.summary}</li>)}</ul>
        </section>
      ) : null}
      {f ? (
        <p className="small dim">This failure would be exported as a regression candidate
          (<span className="mono">python -m forensics export</span>) with status <span className="mono">needs_human_label</span>.</p>
      ) : null}
    </div>
  )
}

export default function RunsView() {
  const [opts, setOpts] = useState(null)
  const [task, setTask] = useState('copy-1')
  const [scenario, setScenario] = useState('provider_down')
  const [prot, setProt] = useState('on')
  const [run, setRun] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  useEffect(() => { getDemoOptions().then(setOpts).catch(() => setMsg('Gateway unreachable.')) }, [])

  async function go() {
    setBusy(true); setMsg('')
    const r = await runDemo(task, scenario, prot)
    setBusy(false)
    if (r.status === 200) setRun(r.data)
    else if (r.status === 429) setMsg(`Rate limited — try again in ${r.retryAfter || 60}s.`)
    else setMsg(`Run failed (${r.status || 'network'}).`)
  }

  return (
    <div className="runs">
      <section className="panel">
        <h2>agent run <span className="dim">simulated · mock providers only</span></h2>
        <div className="controls">
          <label>task <select value={task} onChange={(e) => setTask(e.target.value)}>
            {(opts?.tasks || [{ id: 'copy-1' }]).map((t) => <option key={t.id} value={t.id}>{t.id}</option>)}</select></label>
          <label>simulated fault <select value={scenario} onChange={(e) => setScenario(e.target.value)}>
            {(opts?.scenarios || ['provider_down']).map((s) => <option key={s} value={s}>{s}</option>)}</select></label>
          <label>gateway protections <select value={prot} onChange={(e) => setProt(e.target.value)}>
            <option value="on">ON (failover, breaker, retries, hedging)</option>
            <option value="off">OFF (one provider, no retries)</option></select></label>
          <button className="btn primary" onClick={go} disabled={busy}>{busy ? 'running…' : 'run agent'}</button>
        </div>
        {msg ? <p className="notice small">{msg}</p> : null}
      </section>
      {run ? (
        <div className="grid2">
          <section className="panel">
            <h2>step timeline <span className="dim">{run.task.id} · {run.scenario} · protections {run.protections}</span></h2>
            <p className="dim small">{run.task.description}</p>
            <Timeline run={run} />
            <p className="dim small">Green = served normally · amber = a provider attempt failed and the gateway healed it · red = the caller saw a failure.</p>
          </section>
          <section className="panel"><h2>diagnosis</h2><Diagnosis run={run} /></section>
        </div>
      ) : <p className="dim small">Pick a fault and run the agent: the gateway will route its calls, and you will see where (and whether) it went wrong.</p>}
    </div>
  )
}
