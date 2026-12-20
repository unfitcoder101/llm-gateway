import { useCallback, useEffect, useRef, useState } from 'react'
import { GATEWAY, getStatus, setChaos } from './api.js'
import { whatJustHappened } from './lib/narrate.js'
import { createPoller, pollIntervalFromEnv } from './lib/poller.js'
import PlatformView from './components/PlatformView.jsx'
import RunsView from './components/RunsView.jsx'
import { KNOWN, ProviderRow, SendBox, StatusStrip, Timeline, providerColors } from './components/Panels.jsx'

// How often /status is polled (VITE_POLL_MS, default 5000 ms). Polling pauses while the tab is hidden.
const POLL_MS = pollIntervalFromEnv(import.meta.env.VITE_POLL_MS)

export default function App() {
  const [status, setStatus] = useState(null)
  const [down, setDown] = useState(false)
  const [fetchedAt, setFetchedAt] = useState(Date.now())
  const [now, setNow] = useState(Date.now())
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('control')
  const poller = useRef(null)

  const fetchStatus = useCallback(async () => {
    try {
      const s = await getStatus()
      setStatus(s)
      setFetchedAt(Date.now())
      setDown(false)
    } catch {
      setDown(true) // keep showing the last data, dimmed
    }
  }, [])

  // poll(): fetch now (e.g. after a click) and restart the timer
  const poll = useCallback(() => poller.current?.pollNow(), [])

  useEffect(() => {
    poller.current = createPoller({ fn: fetchStatus, intervalMs: POLL_MS, doc: document })
    poller.current.start()
    const tick = setInterval(() => setNow(Date.now()), 250) // smooth countdowns between polls
    return () => { poller.current.stop(); clearInterval(tick) }
  }, [fetchStatus])

  async function onChaos(name, mode) {
    setBusy(true)
    const r = await setChaos(name, mode)
    setBusy(false)
    if (r.status === 200) setNotice(`${name} set to "${mode}" (simulated chaos).`)
    else if (r.status === 429) setNotice(`Chaos is rate limited — try again in ${r.retryAfter || 60}s.`)
    else if (r.status === 0) setNotice('Gateway unreachable — chaos not applied.')
    else setNotice(`Chaos refused (${r.status}): ${r.data?.error?.message || 'unknown error'}`)
    poll()
  }

  const names = [...KNOWN.filter((n) => status?.providers?.some((p) => p.name === n)),
    ...(status?.providers || []).map((p) => p.name).filter((n) => !KNOWN.includes(n))]
  const colors = providerColors(names)

  return (
    <div className={`app ${down ? 'is-down' : ''}`}>
      <StatusStrip status={status} down={down} fetchedAt={fetchedAt} now={now} pollMs={POLL_MS} />
      {down ? (
        <div className="banner" role="alert">
          Gateway unreachable at <span className="mono">{GATEWAY}</span>. Showing the last known state; retrying every {Math.round(POLL_MS / 1000)}s.
          (A sleeping Render free-tier instance can take a while to wake.)
        </div>
      ) : null}
      <div className="tabs" role="tablist">
        <button role="tab" className="tab" aria-selected={tab === 'control'} onClick={() => setTab('control')}>control room</button>
        <button role="tab" className="tab" aria-selected={tab === 'runs'} onClick={() => setTab('runs')}>agent runs</button>
        <button role="tab" className="tab" aria-selected={tab === 'platform'} onClick={() => setTab('platform')}>platform</button>
      </div>
      {tab === 'runs' ? <RunsView /> : null}
      {tab === 'platform' ? <PlatformView /> : null}
      <div hidden={tab !== 'control'}>
      <p className="happened" aria-live="polite">
        <span className="label">what just happened</span>
        {status ? whatJustHappened(status.requests, status.providers) : 'Connecting to the gateway…'}
      </p>
      <ProviderRow status={status} fetchedAt={fetchedAt} now={now} colors={colors} onChaos={onChaos} busy={busy || down} />
      {notice ? <p className="notice small">{notice}</p> : null}
      <div className="grid2">
        <SendBox now={now} onSent={poll} />
        <Timeline requests={status?.requests} colors={colors} />
      </div>
      </div>
      <footer className="dim small">
        Mock providers are labelled MOCK and return canned text. Chaos results are simulated. Polling <span className="mono">{GATEWAY}/status</span> every {Math.round(POLL_MS / 1000)}s (paused while this tab is hidden).
      </footer>
    </div>
  )
}
