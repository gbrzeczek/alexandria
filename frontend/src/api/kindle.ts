import { request } from './client'
import type { JobDetail, KindleTarget, KindleTargetInput, SendLogPage, SendRequest } from './types'

export const kindleApi = {
  targets: () => request<KindleTarget[]>('GET', '/kindle-targets'),
  createTarget: (body: KindleTargetInput) => request<KindleTarget>('POST', '/kindle-targets', { body }),
  updateTarget: (id: number, body: Partial<KindleTargetInput>) =>
    request<KindleTarget>('PATCH', `/kindle-targets/${id}`, { body }),
  removeTarget: (id: number) => request<void>('DELETE', `/kindle-targets/${id}`),

  /** Queues a `send` job; the copy, size check and SMTP delivery run in the background. */
  send: (bookId: number, body: SendRequest) => request<JobDetail>('POST', `/books/${bookId}/send`, { body }),
  bookLogs: (bookId: number, limit = 100) =>
    request<SendLogPage>('GET', `/books/${bookId}/send-logs`, { params: { limit } }),
  logs: (params: { kindle_target_id?: number | null; limit?: number; offset?: number } = {}) =>
    request<SendLogPage>('GET', '/send-logs', { params }),
}
