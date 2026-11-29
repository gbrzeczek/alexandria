import { request } from './client'
import type { Folder } from './types'

export const foldersApi = {
  list: (libraryId: number) => request<Folder[]>('GET', `/libraries/${libraryId}/folders`),
  create: (libraryId: number, name: string, parentId: number | null = null) =>
    request<Folder>('POST', `/libraries/${libraryId}/folders`, {
      body: { name, parent_id: parentId },
    }),
  update: (id: number, body: { name?: string; parent_id?: number | null }) =>
    request<Folder>('PATCH', `/folders/${id}`, { body }),
  remove: (id: number) => request<void>('DELETE', `/folders/${id}`),
}
