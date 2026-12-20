import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_POLL_MS, MIN_POLL_MS, createPoller, pollIntervalFromEnv } from './poller.js'

function fakeDoc(hidden = false) {
  const handlers = []
  return {
    hidden,
    addEventListener: (_t, h) => handlers.push(h),
    removeEventListener: (_t, h) => handlers.splice(handlers.indexOf(h), 1),
    setHidden(v) { this.hidden = v; handlers.slice().forEach((h) => h()) },
    listeners: () => handlers.length,
  }
}

describe('pollIntervalFromEnv', () => {
  it('defaults to 5000 ms when unset or unusable', () => {
    for (const v of [undefined, null, '', 'abc', 'NaN', 'Infinity']) expect(pollIntervalFromEnv(v)).toBe(DEFAULT_POLL_MS)
    expect(DEFAULT_POLL_MS).toBe(5000)
  })
  it('uses a valid value and never goes below the minimum', () => {
    expect(pollIntervalFromEnv('8000')).toBe(8000)
    expect(pollIntervalFromEnv('5')).toBe(MIN_POLL_MS)
    expect(pollIntervalFromEnv('0')).toBe(MIN_POLL_MS)
  })
})

describe('createPoller', () => {
  it('polls at the interval while the tab is visible', async () => {
    vi.useFakeTimers()
    const fn = vi.fn(async () => {})
    const p = createPoller({ fn, intervalMs: 5000, doc: fakeDoc() })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(10000)
    expect(fn).toHaveBeenCalledTimes(4)
    p.stop()
    vi.useRealTimers()
  })

  it('stops polling while hidden and refreshes at once when visible again', async () => {
    vi.useFakeTimers()
    const doc = fakeDoc()
    const fn = vi.fn(async () => {})
    const p = createPoller({ fn, intervalMs: 5000, doc })
    p.start()
    await vi.advanceTimersByTimeAsync(0)
    doc.setHidden(true)
    await vi.advanceTimersByTimeAsync(60000)
    expect(fn).toHaveBeenCalledTimes(1) // a minute hidden: no calls
    doc.setHidden(false)
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(2) // immediate refresh on return
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(3)
    p.stop()
    vi.useRealTimers()
  })

  it('does not poll at all if it starts hidden, and starts when shown', async () => {
    vi.useFakeTimers()
    const doc = fakeDoc(true)
    const fn = vi.fn(async () => {})
    const p = createPoller({ fn, intervalMs: 5000, doc })
    p.start()
    await vi.advanceTimersByTimeAsync(30000)
    expect(fn).not.toHaveBeenCalled()
    doc.setHidden(false)
    await vi.advanceTimersByTimeAsync(0)
    expect(fn).toHaveBeenCalledTimes(1)
    p.stop()
    vi.useRealTimers()
  })

  it('keeps going after a failed poll and stop() removes the listener and the timer', async () => {
    vi.useFakeTimers()
    const doc = fakeDoc()
    let n = 0
    const fn = vi.fn(async () => { n += 1; if (n === 1) throw new Error('down') })
    const p = createPoller({ fn, intervalMs: 5000, doc })
    p.start()
    await vi.advanceTimersByTimeAsync(0).catch(() => {})
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(2)
    p.stop()
    expect(doc.listeners()).toBe(0)
    await vi.advanceTimersByTimeAsync(20000)
    expect(fn).toHaveBeenCalledTimes(2)
    vi.useRealTimers()
  })
})
