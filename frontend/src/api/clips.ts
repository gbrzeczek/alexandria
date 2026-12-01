import { request } from './client'
import type { ClipRequest, ClipResponse } from './types'

export const clipsApi = {
  /** Queues a `clip` job: the server downloads the page and adds its article as an EPUB. */
  clip: (body: ClipRequest) => request<ClipResponse>('POST', '/clips', { body }),
}
