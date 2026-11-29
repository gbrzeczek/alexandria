import { request } from './client'
import type { Library } from './types'

export const librariesApi = {
  list: () => request<Library[]>('GET', '/libraries'),
  create: (name: string) => request<Library>('POST', '/libraries', { body: { name } }),
  update: (id: number, body: Partial<Pick<Library, 'name' | 'inbox_path' | 'default_kindle_target_id'>>) =>
    request<Library>('PATCH', `/libraries/${id}`, { body }),
  remove: (id: number) => request<void>('DELETE', `/libraries/${id}`),
}
