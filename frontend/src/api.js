// Talks to the gateway. Only PUBLIC headers are ever sent from the browser:
// no gateway key, no chaos token, no provider key. Public traffic is mock-only.

export const GATEWAY = (import.meta.env.VITE_GATEWAY_URL || 'http://localhost:8000').replace(/\/$/, '')

const PUBLIC_HEADERS = { 'content-type': 'application/json', 'x-tenant': 'public-demo', 'x-feature': 'control-room' }

function newRequestId() {
  if (globalThis.crypto && crypto.randomUUID) return crypto.randomUUID()
  return 'ui-' + Math.random().toString(36).slice(2) + Date.now().toString(36)
}

async function withTimeout(url, opts = {}, ms = 8000) {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), ms)
  try {
    return await fetch(url, { ...opts, signal: ctl.signal })
  } finally {
    clearTimeout(t)
  }
}

export async function getStatus() {
  const r = await withTimeout(`${GATEWAY}/status`, {}, 5000)
  if (!r.ok) throw new Error(`status ${r.status}`)
  return r.json()
}

async function readJson(r) {
  try {
    return await r.json()
  } catch {
    return null
  }
}

// Returns a plain object describing the outcome; never throws.
export async function sendChat(text) {
  const requestId = newRequestId()
  const started = performance.now()
  try {
    const r = await withTimeout(`${GATEWAY}/v1/chat/completions`, {
      method: 'POST',
      headers: { ...PUBLIC_HEADERS, 'x-request-id': requestId },
      body: JSON.stringify({ messages: [{ role: 'user', content: text }] }),
    }, 40_000)
    const data = await readJson(r)
    return {
      status: r.status,
      servedBy: r.headers.get('x-served-by'),
      requestId: r.headers.get('x-request-id') || requestId,
      retryAfter: Number(r.headers.get('retry-after')) || 0,
      latencyMs: Math.round(performance.now() - started),
      data,
    }
  } catch (e) {
    return { status: 0, requestId, latencyMs: Math.round(performance.now() - started), error: String(e.message || e) }
  }
}

export async function setChaos(provider, mode) {
  try {
    const r = await withTimeout(`${GATEWAY}/chaos/${encodeURIComponent(provider)}?mode=${mode}`, { method: 'POST' })
    return { status: r.status, retryAfter: Number(r.headers.get('retry-after')) || 0, data: await readJson(r) }
  } catch (e) {
    return { status: 0, error: String(e.message || e) }
  }
}

// ---- agent run demo (mock-only, simulated; the gateway runs it in a private sandboxed instance) ----

export async function getDemoOptions() {
  const r = await withTimeout(`${GATEWAY}/demo/options`, {}, 5000)
  if (!r.ok) throw new Error(`options ${r.status}`)
  return r.json()
}

export async function runDemo(task, scenario, protections) {
  try {
    const q = new URLSearchParams({ task, scenario, protections })
    const r = await withTimeout(`${GATEWAY}/demo/agent-run?${q}`, { method: 'POST' }, 30_000)
    return { status: r.status, retryAfter: Number(r.headers.get('retry-after')) || 0, data: await readJson(r) }
  } catch (e) {
    return { status: 0, error: String(e.message || e) }
  }
}

export async function getPlatformSummary() {
  const r = await withTimeout('/platform-summary.json', {}, 5000)
  if (!r.ok) throw new Error(`summary ${r.status}`)
  return r.json()
}

export async function runCanary() {
  try {
    const r = await withTimeout(`${GATEWAY}/demo/canary`, { method: 'POST' }, 30_000)
    return { status: r.status, retryAfter: Number(r.headers.get('retry-after')) || 0, data: await readJson(r) }
  } catch (e) {
    return { status: 0, error: String(e.message || e) }
  }
}
