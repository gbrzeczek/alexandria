export const API_BASE = '/api/v1'

let unauthorizedHandler: (() => void) | null = null

export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
  }
}

/** The server could not be reached at all (no network, or the server is down). */
export class OfflineError extends ApiError {
  constructor() {
    super(0, 'You are offline: the Alexandria server cannot be reached.')
  }
}

export function isOfflineError(e: unknown): boolean {
  return e instanceof OfflineError
}

// --- Connectivity ---------------------------------------------------------------------------------
// Whether the last request reached the server. A failed fetch (not an HTTP error) means offline;
// any answer from the server, or the browser's `online` event, means online again.

type ConnectivityListener = (online: boolean) => void
const connectivityListeners = new Set<ConnectivityListener>()
let serverReachable = typeof navigator === 'undefined' ? true : navigator.onLine !== false

export function isServerReachable(): boolean {
  return serverReachable
}

export function onConnectivity(listener: ConnectivityListener): () => void {
  connectivityListeners.add(listener)
  return () => connectivityListeners.delete(listener)
}

export function reportConnectivity(online: boolean): void {
  if (online === serverReachable) return
  serverReachable = online
  for (const listener of connectivityListeners) listener(online)
}

/** `fetch`, with a network failure reported (and thrown) as an `OfflineError`. */
export async function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  let res: Response
  try {
    res = await fetch(input, init)
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    reportConnectivity(false)
    throw new OfflineError()
  }
  // A gateway in front of a stopped server answers 502/503/504: the server is not reachable.
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    reportConnectivity(false)
    throw new OfflineError()
  }
  reportConnectivity(true)
  return res
}

type Params = Record<string, string | number | boolean | null | undefined | (string | number)[]>

export function buildQuery(params: Params = {}): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) value.forEach((v) => search.append(key, String(v)))
    else search.set(key, String(value))
  }
  const s = search.toString()
  return s ? `?${s}` : ''
}

async function parseError(res: Response): Promise<ApiError> {
  let message = res.statusText || `Request failed (${res.status})`
  try {
    const body = await res.json()
    if (typeof body?.detail === 'string') message = body.detail
    else if (Array.isArray(body?.detail) && body.detail[0]?.msg) message = body.detail[0].msg
  } catch {
    /* not JSON */
  }
  return new ApiError(res.status, message)
}

export async function request<T>(
  method: string,
  path: string,
  options: { params?: Params; body?: unknown; signal?: AbortSignal; keepalive?: boolean } = {},
): Promise<T> {
  const init: RequestInit = {
    method,
    signal: options.signal,
    keepalive: options.keepalive,
    headers: {},
  }
  if (options.body !== undefined) {
    init.body = JSON.stringify(options.body)
    ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
  }
  const res = await apiFetch(`${API_BASE}${path}${buildQuery(options.params)}`, init)
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/')) {
      unauthorizedHandler?.()
    }
    throw await parseError(res)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

/** Multipart upload with progress (fetch has no upload progress events). */
export function uploadWithProgress<T>(
  path: string,
  form: FormData,
  onProgress: (fraction: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE}${path}`)
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total)
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response as T)
      else reject(new ApiError(xhr.status, xhr.response?.detail ?? 'Upload failed'))
    }
    xhr.onerror = () => {
      reportConnectivity(false)
      reject(new OfflineError())
    }
    xhr.send(form)
  })
}
