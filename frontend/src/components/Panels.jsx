import { useState } from 'react'
import { breakerView, secondsLeft } from '../lib/countdown.js'
import { sendChat } from '../api.js'

// Fixed card order from SPEC; anything else the server reports is appended.
export const KNOWN = ['groq', 'gemini', 'mock-a', 'mock-b']
const FAILED = new Set(['server_error', 'timeout', 'auth', 'bad_request', 'rate_limited'])

// One colour per provider for the traffic views: first provider = accent, rest = greys.
export function providerColors(names) {
  const greys = ['var(--p2)', 'var(--p3)', 'var(--p4)', 'var(--p5)']
  return Object.fromEntries(names.map((n, i) => [n, i === 0 ? 'var(--accent)' : greys[(i - 1) % greys.length]]))
}

// Brand mark: one request, two routes. The dashed route is the failover path.
function Mark() {
  return (
    <svg className="mark" viewBox="0 0 28 20" aria-hidden="true">
      <circle cx="3" cy="10" r="2.4" fill="currentColor" />
      <path d="M5.4 10H12c3 0 3-6 7-6h6" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M12 10c3 0 3 6 7 6h6" fill="none" stroke="currentColor" strokeWidth="1.6" strokeDasharray="2.2 2.2" opacity=".75" />
      <circle cx="25.4" cy="4" r="1.8" fill="currentColor" /><circle cx="25.4" cy="16" r="1.8" fill="none" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  )
}

function Lock() {
  return (
    <svg className="lock" viewBox="0 0 16 16" aria-hidden="true">
      <rect x="3" y="7" width="10" height="7" rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}

export function StatusStrip({ status, down, fetchedAt, now, pollMs = 5000 }) {
  const u = status?.usage
  const cfg = status?.config
  const pct = u ? Math.min(100, (u.requests_today / Math.max(1, u.daily_cap)) * 100) : 0
  return (
    <header className="strip">
      <div className="brand"><Mark />LLM&nbsp;GATEWAY <span className="dim">// control room</span></div>
      <Stat label="link" value={<><i className={`pulse ${down ? 'off' : status ? 'on' : ''}`} aria-hidden="true" />{down ? 'DOWN' : status ? 'LIVE' : '…'}</>} tone={down ? 'bad' : 'ok'}
        hint={down ? `retrying every ${Math.round(pollMs / 1000)}s` : status ? `updated ${Math.max(0, Math.round((now - fetchedAt) / 1000))}s ago` : ''} />
      <Stat label="state" value={status ? status.state_backend.toUpperCase() : '—'}
        tone={status?.state_backend === 'redis' ? 'ok' : 'warn'}
        hint={status?.state_backend === 'memory' ? 'not shared across instances' : 'shared'} />
      <div className="stat wide">
        <span className="label">today</span>
        <span className="num">{u ? `${u.requests_today} / ${u.daily_cap}` : '—'}</span>
        <span className="bar"><span style={{ width: `${pct}%` }} /></span>
      </div>
      <Stat label="rate left" value={u ? `${u.rate_limit_left} / ${u.rate_limit_per_min}` : '—'} hint="this IP, this minute"
        tone={u && u.rate_limit_left === 0 ? 'bad' : undefined} />
      <Stat label="real providers" value={cfg?.real_providers_enabled ? 'KEY ONLY' : 'OFF'}
        hint={cfg?.real_providers_enabled ? 'public traffic → mocks' : 'mock-only demo'} />
    </header>
  )
}

function Stat({ label, value, hint, tone }) {
  return (
    <div className="stat">
      <span className="label">{label}</span>
      <span className={`num ${tone || ''}`}>{value}</span>
      {hint ? <span className="hint">{hint}</span> : null}
    </div>
  )
}

function lastLatency(name, requests) {
  for (const r of requests) {
    const a = (r.attempts || []).filter((x) => x.provider === name && !x.outcome.startsWith('skipped'))
    if (a.length) return a[a.length - 1]
  }
  return null
}

export function ProviderRow({ status, fetchedAt, now, colors, onChaos, busy }) {
  const providers = status?.providers || []
  const requests = status?.requests || []
  const names = [...KNOWN, ...providers.map((p) => p.name).filter((n) => !KNOWN.includes(n))]
  const chrono = [...requests].reverse() // oldest -> newest for the lanes
  const missing = names.filter((n) => !providers.some((x) => x.name === n))
  return (
    <>
    {missing.length ? (
      <p className="unconfigured" aria-label="providers not configured">
        {missing.map((n) => <span key={n} className="tag">{n} · {n.startsWith('mock') ? 'MOCK' : 'REAL'}</span>)}
        <span className="dim small">not configured on this server{status ? ' (the public demo only needs the mocks)' : ''}</span>
      </p>
    ) : null}
    <section className="providers" aria-label="providers">
      {names.map((name) => {
        const p = providers.find((x) => x.name === name)
        if (!p) return null
        const v = breakerView(p, fetchedAt, now)
        const last = lastLatency(name, requests)
        const isMock = p.kind === 'mock'
        return (
          <article key={name} className={`card tone-${v.tone}`}>
            <div className="card-head">
              <span className="pname" style={{ '--swatch': colors[name] }}>{name}</span>
              <span className={`tag ${isMock ? 'mock' : ''}`}>{isMock ? 'MOCK' : 'REAL'}</span>
            </div>
            <div className="breaker">
              <span className={`state ${v.tone}`}>{v.label}</span>
              <span className="dim small">{v.detail}</span>
            </div>
            <dl className="kv">
              <dt>last call</dt>
              <dd className="num">{last ? `${Math.round(last.latency_ms)} ms` : '—'} {last && last.outcome !== 'ok' ? <em className="bad">{last.outcome}</em> : null}</dd>
              <dt>window</dt>
              <dd className="num">{p.window_failures}/{p.window_size} failed</dd>
              <dt>chaos</dt>
              <dd className={p.chaos !== 'ok' ? 'warn' : 'dim'}>{p.chaos}{p.chaos !== 'ok' ? ' (simulated)' : ''}</dd>
              {p.rate_limit_left_s > 0 ? (<><dt>429 wait</dt><dd className="num warn">{secondsLeft(p.rate_limit_left_s, fetchedAt, now)}s</dd></>) : null}
            </dl>
            <Lane name={name} chrono={chrono} color={colors[name]} />
            {isMock ? (
              <div className="chaos" role="group" aria-label={`chaos for ${name}`}>
                {['fail', 'slow', 'ok'].map((m) => (
                  <button key={m} type="button" disabled={busy} className={`btn ${p.chaos === m ? 'on' : ''} ${m}`}
                    onClick={() => onChaos(name, m)}>{m}</button>
                ))}
              </div>
            ) : (
              <div className="locked"><Lock /> operator only{status?.config?.real_providers_enabled ? '' : ' · public traffic skips it'}</div>
            )}
          </article>
        )
      })}
    </section>
    </>
  )
}

// 50 cells, oldest -> newest: filled = this provider served it, ring = it failed, dash = skipped.
function Lane({ name, chrono, color }) {
  const cells = chrono.slice(-50)
  return (
    <div className="lane" title={`traffic path: last ${cells.length} requests, oldest left`}>
      {Array.from({ length: 50 }, (_, i) => {
        const r = cells[i - (50 - cells.length)]
        if (!r) return <i key={i} className="cell empty" />
        const mine = (r.attempts || []).filter((a) => a.provider === name)
        const served = r.served_by === name
        const failed = mine.some((a) => FAILED.has(a.outcome))
        const skipped = mine.some((a) => a.outcome.startsWith('skipped'))
        const cls = served ? 'served' : failed ? 'failed' : skipped ? 'skipped' : 'none'
        return <i key={i} className={`cell ${cls}`} style={served ? { background: color } : undefined} />
      })}
    </div>
  )
}

export function Timeline({ requests, colors }) {
  const chrono = [...(requests || [])].reverse().slice(-50)
  const W = 10
  return (
    <section className="panel">
      <h2>failover timeline <span className="dim">last {chrono.length} · oldest → newest</span></h2>
      <svg className="timeline" viewBox={`0 0 ${50 * W} 44`} preserveAspectRatio="none" role="img"
        aria-label="each bar is one request, coloured by the provider that served it">
        {Array.from({ length: 50 - chrono.length }, (_, i) => (
          <rect key={`g${i}`} x={i * W + 1} y={10} width={W - 2} height={30} fill="none" stroke="var(--line)" />
        ))}
        {chrono.map((r, i) => {
          const x = (50 - chrono.length + i) * W
          const fill = r.served_by ? colors[r.served_by] || 'var(--p5)' : 'var(--bad)'
          return (
            <g key={`${r.request_id}-${i}`}>
              <rect x={x + 1} y={10} width={W - 2} height={30} fill={fill} opacity={r.served_by ? 1 : 0.9}>
                <title>{`${r.request_id} → ${r.served_by || 'none'} · ${r.status} · ${r.latency_ms} ms · ${r.failovers} failover(s)`}</title>
              </rect>
              {r.failovers > 0 ? <rect x={x + 1} y={2} width={W - 2} height={5} fill="var(--fg)" /> : null}
            </g>
          )
        })}
      </svg>
      <div className="legend">
        {Object.entries(colors).map(([n, c]) => <span key={n}><i style={{ background: c }} />{n}</span>)}
        <span><i style={{ background: 'var(--bad)' }} />no provider (503)</span>
        <span><i className="tick" />failover happened</span>
      </div>
      <RecentTable requests={requests} />
    </section>
  )
}

function RecentTable({ requests }) {
  const rows = (requests || []).slice(0, 8)
  if (!rows.length) return <p className="dim small">no requests yet</p>
  return (
    <table className="recent requests">
      <thead><tr><th>request</th><th>served by</th><th>status</th><th>latency</th><th>failovers</th></tr></thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${r.request_id}-${i}`}>
            <td className="mono trunc">{r.request_id}</td>
            <td>{r.served_by || <span className="bad">none</span>}</td>
            <td className={`num ${r.status >= 500 ? 'bad' : ''}`}>{r.status}</td>
            <td className="num">{Math.round(r.latency_ms)} ms</td>
            <td className={`num ${r.failovers ? 'warn' : 'dim'}`}>{r.failovers}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function SendBox({ now, onSent }) {
  const [text, setText] = useState('Say hello in five words.')
  const [res, setRes] = useState(null)
  const [sending, setSending] = useState(false)
  const [blockedUntil, setBlockedUntil] = useState(0)
  const wait = blockedUntil > now ? Math.ceil((blockedUntil - now) / 1000) : 0

  async function send(e) {
    e.preventDefault()
    setSending(true)
    const r = await sendChat(text)
    setSending(false)
    setRes(r)
    if (r.status === 429 && r.retryAfter) setBlockedUntil(Date.now() + r.retryAfter * 1000)
    onSent()
  }

  return (
    <section className="panel">
      <h2>send request <span className="dim">public headers · no key · mock-only</span></h2>
      <form onSubmit={send} className="send">
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={8000} aria-label="message" />
        <button className="btn primary" disabled={sending || wait > 0 || !text.trim()}>
          {sending ? 'sending…' : wait > 0 ? `wait ${wait}s` : 'send ↵'}
        </button>
      </form>
      <Result res={res} wait={wait} />
    </section>
  )
}

function Result({ res, wait }) {
  if (!res) return <p className="dim small">Reply, x-served-by, x-request-id and browser-measured latency appear here.</p>
  const err = res.data?.error
  let body
  if (res.status === 0) {
    body = <p className="bad">Gateway unreachable ({res.error}). If it is on Render's free tier it may be waking up — try again in a moment.</p>
  } else if (res.status === 429) {
    body = (
      <p className="warn">
        {err?.type === 'daily_cap_reached'
          ? 'The demo has used its daily request allowance. It resets at midnight UTC.'
          : 'Too many requests from your IP this minute.'}{' '}
        {wait > 0 ? `You can send again in ${wait}s.` : 'You can send again now.'}
      </p>
    )
  } else if (res.status === 413) {
    body = <p className="warn">That message is too large for the public demo ({err?.message}). Shorten it and try again.</p>
  } else if (res.status >= 400) {
    body = <p className="bad">{res.status} {err?.type}: {err?.message}</p>
  } else {
    body = <pre className="reply">{res.data?.choices?.[0]?.message?.content ?? JSON.stringify(res.data)}</pre>
  }
  return (
    <div className="result">
      <dl className="kv row">
        <dt>status</dt><dd className={`num ${res.status >= 400 || res.status === 0 ? 'bad' : 'ok'}`}>{res.status || '—'}</dd>
        <dt>x-served-by</dt><dd className="num accent">{res.servedBy || '—'}</dd>
        <dt>latency</dt><dd className="num">{res.latencyMs} ms</dd>
        <dt>x-request-id</dt><dd className="mono trunc">{res.requestId}</dd>
      </dl>
      {body}
    </div>
  )
}
