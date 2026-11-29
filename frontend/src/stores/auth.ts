import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { authApi, type AuthSettingsUpdate, type AuthSetupRequest, type AuthStatus } from '@/api'

export const useAuthStore = defineStore('auth', () => {
  const status = ref<AuthStatus | null>(null)
  const loaded = ref(false)
  const error = ref<string | null>(null)
  let inflight: Promise<AuthStatus> | null = null

  const enabled = computed(() => status.value?.enabled ?? false)
  const setupRequired = computed(() => status.value?.setup_required ?? false)
  const authenticated = computed(() => status.value?.authenticated ?? false)
  const lockedByEnv = computed(() => status.value?.locked_by_env ?? false)
  const canAccessApp = computed(
    () => loaded.value && !error.value && !setupRequired.value && (!enabled.value || authenticated.value),
  )

  async function load(force = false): Promise<AuthStatus> {
    if (loaded.value && status.value && !force) return status.value
    if (!inflight || force) {
      inflight = authApi
        .status()
        .then((s) => {
          status.value = s
          loaded.value = true
          error.value = null
          return s
        })
        .catch((e) => {
          error.value = (e as Error).message
          throw e
        })
        .finally(() => {
          inflight = null
        })
    }
    return inflight
  }

  async function setup(req: AuthSetupRequest): Promise<AuthStatus> {
    const s = await authApi.setup(req)
    status.value = s
    loaded.value = true
    error.value = null
    return s
  }

  async function login(password: string): Promise<AuthStatus> {
    const s = await authApi.login(password)
    status.value = s
    loaded.value = true
    error.value = null
    return s
  }

  async function logout(): Promise<void> {
    await authApi.logout()
    if (status.value) {
      status.value = { ...status.value, authenticated: !status.value.enabled }
    }
  }

  async function updateSettings(req: AuthSettingsUpdate): Promise<AuthStatus> {
    const s = await authApi.updateSettings(req)
    status.value = s
    loaded.value = true
    return s
  }

  function markUnauthenticated() {
    if (status.value) {
      status.value = { ...status.value, enabled: true, authenticated: false }
    }
  }

  return {
    status,
    loaded,
    error,
    enabled,
    setupRequired,
    authenticated,
    lockedByEnv,
    canAccessApp,
    load,
    setup,
    login,
    logout,
    updateSettings,
    markUnauthenticated,
  }
})
