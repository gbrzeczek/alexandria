/** localStorage for per-viewer conveniences only; every access may throw (private mode). */
export function readPref<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(`alexandria:${key}`)
    return raw === null ? fallback : (JSON.parse(raw) as T)
  } catch {
    return fallback
  }
}

export function writePref(key: string, value: unknown): void {
  try {
    localStorage.setItem(`alexandria:${key}`, JSON.stringify(value))
  } catch {
    /* ignore */
  }
}
