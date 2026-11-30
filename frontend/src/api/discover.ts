import { request } from './client'
import type {
  DiscoverFetchRequest,
  DiscoverPage,
  DiscoverQuery,
  DiscoverSource,
  DiscoverSourcePatch,
  JobDetail,
} from './types'

export const discoverApi = {
  sources: () => request<DiscoverSource[]>('GET', '/discover/sources'),
  updateSource: (name: string, body: DiscoverSourcePatch) =>
    request<DiscoverSource>('PATCH', `/discover/sources/${name}`, { body }),
  /** Queues a `catalog_sync` job (the catalogue downloads in the background). */
  sync: (name: string) => request<DiscoverSource>('POST', `/discover/sources/${name}/sync`),
  /** Searches the local copy of the catalogues; never waits on the network. */
  search: ({ q, ...rest }: DiscoverQuery, signal?: AbortSignal) =>
    request<DiscoverPage>('GET', '/discover/search', { params: { q, ...rest }, signal }),
  /** Queues a `fetch` job that downloads the book and adds it like an upload. */
  fetch: (body: DiscoverFetchRequest) => request<JobDetail>('POST', '/discover/fetch', { body }),
}
