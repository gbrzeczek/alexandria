import { describe, expect, it } from 'vitest'
import { isTap, swipeDirection, tapZone } from '../pwa'

describe('swipeDirection', () => {
  it('turns forwards on a leftward swipe and back on a rightward one', () => {
    expect(swipeDirection({ dx: -120, dy: 10, dt: 200 })).toBe('next')
    expect(swipeDirection({ dx: 90, dy: -12, dt: 300 })).toBe('prev')
  })
  it('ignores short, slow and mostly vertical movements', () => {
    expect(swipeDirection({ dx: -20, dy: 0, dt: 100 })).toBeNull()
    expect(swipeDirection({ dx: -200, dy: 0, dt: 1200 })).toBeNull()
    expect(swipeDirection({ dx: -80, dy: 70, dt: 200 })).toBeNull()
  })
})

describe('isTap', () => {
  it('accepts a short touch that barely moves', () => {
    expect(isTap({ dx: 3, dy: -4, dt: 120 })).toBe(true)
  })
  it('rejects drags and long presses', () => {
    expect(isTap({ dx: 30, dy: 0, dt: 120 })).toBe(false)
    expect(isTap({ dx: 0, dy: 0, dt: 650 })).toBe(false)
  })
})

describe('tapZone', () => {
  it('maps the outer quarters to page turns and the middle to nothing', () => {
    expect(tapZone(110, 100, 400)).toBe('prev')
    expect(tapZone(300, 100, 400)).toBeNull()
    expect(tapZone(480, 100, 400)).toBe('next')
  })
  it('handles an unmeasured page', () => {
    expect(tapZone(10, 0, 0)).toBeNull()
  })
})
