import { request } from './client'
import type { AuthSettingsUpdate, AuthSetupRequest, AuthStatus } from './types'

export const authApi = {
  status: () => request<AuthStatus>('GET', '/auth/status'),
  setup: (body: AuthSetupRequest) => request<AuthStatus>('POST', '/auth/setup', { body }),
  login: (password: string) => request<AuthStatus>('POST', '/auth/login', { body: { password } }),
  logout: () => request<void>('POST', '/auth/logout'),
  updateSettings: (body: AuthSettingsUpdate) =>
    request<AuthStatus>('PATCH', '/auth/settings', { body }),
}
