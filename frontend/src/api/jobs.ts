import { request } from './client'
import type { JobDetail, JobPage, JobStatus } from './types'

export interface JobQuery {
  status?: JobStatus[]
  book_id?: number
  limit?: number
  offset?: number
}

export const jobsApi = {
  list: (query: JobQuery = {}, signal?: AbortSignal) =>
    request<JobPage>('GET', '/jobs', { params: { ...query }, signal }),
  get: (id: number, signal?: AbortSignal) => request<JobDetail>('GET', `/jobs/${id}`, { signal }),
  retry: (id: number) => request<JobDetail>('POST', `/jobs/${id}/retry`),
  cancel: (id: number) => request<JobDetail>('POST', `/jobs/${id}/cancel`),
}
