import { request } from './client'
import type {
  AITestRequest,
  AppSettings,
  ConnectionTestResult,
  SettingsPatch,
  SMTPSettingsPatch,
} from './types'

export const settingsApi = {
  get: () => request<AppSettings>('GET', '/settings'),
  update: (body: SettingsPatch) => request<AppSettings>('PATCH', '/settings', { body }),
  testSmtp: (body?: SMTPSettingsPatch) =>
    request<ConnectionTestResult>('POST', '/settings/test-smtp', { body: body ?? {} }),
  testAi: (body: AITestRequest) =>
    request<ConnectionTestResult>('POST', '/settings/test-ai', { body }),
}
