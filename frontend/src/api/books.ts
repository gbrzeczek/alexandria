import { API_BASE, request, uploadWithProgress } from './client'
import type {
  Book,
  BookDetail,
  BookPage,
  BookQuery,
  BookUpdate,
  BulkRequest,
  BulkResponse,
  ConvertRequest,
  JobDetail,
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
  remove: (id: number) => request<void>('DELETE', `/books/${id}`),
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

  epubUrl: (id: number) => `${API_BASE}/books/${id}/files/epub`,
  originalUrl: (id: number) => `${API_BASE}/books/${id}/files/original`,
  coverUrl: (id: number) => `${API_BASE}/books/${id}/files/cover`,
}
