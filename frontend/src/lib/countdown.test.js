import { describe, expect, it } from 'vitest'
import { breakerView, secondsLeft } from './countdown.js'

describe('secondsLeft', () => {
  it('counts down locally between polls', () => {
    expect(secondsLeft(30, 1000, 1000)).toBe(30)
    expect(secondsLeft(30, 1000, 11_000)).toBe(20)
    expect(secondsLeft(30, 1000, 11_400)).toBe(20) // rounds up: 19.6 s -> "20"
  })
  it('never goes below zero and tolerates missing values', () => {
    expect(secondsLeft(5, 0, 60_000)).toBe(0)
    expect(secondsLeft(undefined, 0, 0)).toBe(0)
  })
})

describe('breakerView', () => {
  it('shows a countdown to half-open while open', () => {
    const v = breakerView({ breaker: 'open', cooldown_left_s: 30 }, 0, 12_000)
    expect(v).toEqual({ label: 'OPEN', tone: 'bad', detail: 'half-open in 18s' })
  })
  it('says probing once the cooldown has run out locally', () => {
    expect(breakerView({ breaker: 'open', cooldown_left_s: 2 }, 0, 5_000).detail).toBe('probe on next request')
  })
  it('labels half-open and closed', () => {
    expect(breakerView({ breaker: 'half_open' }, 0, 0)).toEqual({ label: 'HALF-OPEN', tone: 'warn', detail: 'probing' })
    expect(breakerView({ breaker: 'closed' }, 0, 0).label).toBe('CLOSED')
  })
})
