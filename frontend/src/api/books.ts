import { API_BASE, ApiError, request, uploadWithProgress } from './client'
import type {
  Book,
  BookDetail,
  BookJobResponse,
  BookPage,
  BookQuery,
  BookUpdate,
  BulkRequest,
  BulkResponse,
  ConvertRequest,
  EmptyTrashResponse,
  EnrichApply,
  EnrichRequest,
  JobDetail,
  TrashPage,
  UploadResult,
} from './types'

export const booksApi = {
  list: (libraryId: number, query: BookQuery, signal?: AbortSignal) =>
    request<BookPage>('GET', `/libraries/${libraryId}/books`, { params: { ...query }, signal }),

  /** Fetch every page; the grid needs the full ordered list for grouping and selection. */
  async listAll(libraryId: number, query: BookQuery, signal?: AbortSignal): Promise<Book[]> {
    const limit = 1000
    const first = await booksApi.list(libraryId, { ...query, page: 1, limit }, signal)
    const items = [...first.items]
    const pages = Math.ceil(first.total / limit)
    for (let page = 2; page <= pages; page++) {
      const next = await booksApi.list(libraryId, { ...query, page, limit }, signal)
      items.push(...next.items)
    }
    return items
  },

  get: (id: number, signal?: AbortSignal) => request<BookDetail>('GET', `/books/${id}`, { signal }),
  update: (id: number, body: BookUpdate) => request<BookDetail>('PATCH', `/books/${id}`, { body }),
  setProgress: (id: number, body: { progress: number | null; cfi: string | null }, keepalive = false) =>
    request<Book>('PUT', `/books/${id}/progress`, { body, keepalive }),
  remove: (id: number, permanent = false) =>
    request<void>('DELETE', `/books/${id}`, { params: permanent ? { permanent: true } : undefined }),
  listTrash: (libraryId: number, page = 1, limit = 100, signal?: AbortSignal) =>
    request<TrashPage>('GET', `/libraries/${libraryId}/trash`, { params: { page, limit }, signal }),
  restore: (id: number) => request<Book>('POST', `/books/${id}/restore`),
  emptyTrash: (libraryId: number) =>
    request<EmptyTrashResponse>('POST', `/libraries/${libraryId}/trash/empty`),
  copy: (id: number, targetLibraryId: number, targetFolderId: number | null = null) =>
    request<Book>('POST', `/books/${id}/copy`, {
      body: { target_library_id: targetLibraryId, target_folder_id: targetFolderId },
    }),
  bulk: (libraryId: number, body: BulkRequest) =>
    request<BulkResponse>('POST', `/libraries/${libraryId}/books/bulk`, { body }),

  async upload(
    libraryId: number,
    file: File,
    folderId: number | null,
    onProgress: (fraction: number) => void,
  ): Promise<UploadResult> {
    const form = new FormData()
    form.append('files', file, file.name)
    if (folderId !== null) form.append('folder_id', String(folderId))
    const res = await uploadWithProgress<{ results: UploadResult[] }>(
      `/libraries/${libraryId}/books/upload`,
      form,
      onProgress,
    )
    const result = res.results[0]
    if (!result) throw new Error('Empty upload response')
    return result
  },

  convert: (id: number, body: ConvertRequest) =>
    request<JobDetail>('POST', `/books/${id}/convert`, { body }),

  enrich: (id: number, body: EnrichRequest = {}) =>
    request<JobDetail>('POST', `/books/${id}/enrich`, { body }),
  applyEnrichment: (id: number, body: EnrichApply) =>
    request<BookJobResponse>('POST', `/books/${id}/enrich/apply`, { body }),
  coverFromUrl: (id: number, url: string) =>
    request<BookJobResponse>('PUT', `/books/${id}/cover`, { body: { url } }),
  async uploadCover(id: number, file: File): Promise<BookJobResponse> {
    const form = new FormData()
    form.append('file', file, file.name)
    const res = await fetch(`${API_BASE}/books/${id}/cover`, { method: 'PUT', body: form })
    if (!res.ok) {
      let message = `Upload failed (${res.status})`
      try {
        const body = await res.json()
        if (typeof body?.detail === 'string') message = body.detail
      } catch {
        /* not JSON */
      }
      throw new ApiError(res.status, message)
    }
    return (await res.json()) as BookJobResponse
  },

  epubUrl: (id: number) => `${API_BASE}/books/${id}/files/epub`,
  originalUrl: (id: number) => `${API_BASE}/books/${id}/files/original`,
  /** Versioned URLs are cached forever by the browser; a new cover gets a new version. */
  coverUrl: (id: number, version?: string | null) =>
    `${API_BASE}/books/${id}/files/cover${version ? `?v=${version}` : ''}`,
}
