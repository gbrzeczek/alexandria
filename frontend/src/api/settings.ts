import { request } from './client'
import type { AppSettings, SettingsPatch } from './types'

export const settingsApi = {
  get: () => request<AppSettings>('GET', '/settings'),
  update: (body: SettingsPatch) => request<AppSettings>('PATCH', '/settings', { body }),
}
