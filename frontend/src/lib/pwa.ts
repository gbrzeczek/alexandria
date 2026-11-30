// Installed web app (PWA) support: service worker registration and updates, the status-bar
// colour, and the touch gestures of the reader. Gesture maths is pure and unit-tested.

/** True when launched from the home screen (iOS sets navigator.standalone). */
export function isStandalone(): boolean {
  if (typeof window === 'undefined') return false
  return (
    window.matchMedia?.('(display-mode: standalone)').matches === true ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  )
}

let updateReady = false

/** A newer build took over while this page was open: the next navigation should reload. */
export function hasPendingUpdate(): boolean {
  return updateReady
}

export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
  const hadController = navigator.serviceWorker.controller !== null
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (hadController) updateReady = true
  })
  window.addEventListener('load', () => {
    navigator.serviceWorker
      .register('/sw.js', { scope: '/' })
      .then((registration) => {
        // Installed apps stay suspended in memory for days: look for a new build on return.
        document.addEventListener('visibilitychange', () => {
          if (document.visibilityState === 'visible') registration.update().catch(() => {})
        })
      })
      .catch(() => {})
  })
  // A lazily loaded view from a build that was replaced since this page loaded: reload once.
  window.addEventListener('vite:preloadError', (event) => {
    const key = 'alexandria:preload-reload'
    try {
      if (sessionStorage.getItem(key)) return
      sessionStorage.setItem(key, '1')
    } catch {
      return
    }
    event.preventDefault()
    window.location.reload()
  })
  window.addEventListener('load', () => {
    try {
      sessionStorage.removeItem('alexandria:preload-reload')
    } catch {
      /* storage unavailable */
    }
  })
}

const DEFAULT_THEME_COLOR = '#F3EADA'

/** Paint the browser chrome / iOS status bar; `null` restores the app's parchment. */
export function setThemeColor(color: string | null): void {
  if (typeof document === 'undefined') return
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (meta) meta.content = color ?? DEFAULT_THEME_COLOR
}

// --- Reader gestures ---------------------------------------------------------------------------

export type TurnDirection = 'next' | 'prev'

export interface SwipeInput {
  dx: number
  dy: number
  /** Milliseconds between touchstart and touchend. */
  dt: number
}

const SWIPE_MIN_PX = 40
const SWIPE_MAX_MS = 700

/** A quick, mostly horizontal swipe turns the page: leftwards is forwards. */
export function swipeDirection({ dx, dy, dt }: SwipeInput): TurnDirection | null {
  if (dt > SWIPE_MAX_MS || Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < Math.abs(dy) * 1.5) return null
  return dx < 0 ? 'next' : 'prev'
}

/** A tap moves at most this far, and is not a long press (which selects text). */
export function isTap({ dx, dy, dt }: SwipeInput): boolean {
  return Math.hypot(dx, dy) < 10 && dt < 400
}

/** Taps on the outer quarter of the page turn it, like a printed book's margins. */
export function tapZone(x: number, left: number, width: number): TurnDirection | null {
  if (width <= 0) return null
  const f = (x - left) / width
  if (f < 0.25) return 'prev'
  if (f > 0.75) return 'next'
  return null
}
