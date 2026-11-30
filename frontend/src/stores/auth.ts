import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  authApi,
  isOfflineError,
  type AuthSettingsUpdate,
  type AuthSetupRequest,
  type AuthStatus,
} from '@/api'
import { offlineDb } from '@/lib/offlineDb'

/** The last status the server gave, so the installed app can start offline (SPEC §3.9). */
const SNAPSHOT = 'auth'

export const useAuthStore = defineStore('auth', () => {
  const status = ref<AuthStatus | null>(null)
  const loaded = ref(false)
  const error = ref<string | null>(null)
  let inflight: Promise<AuthStatus> | null = null

  function apply(s: AuthStatus): AuthStatus {
    status.value = s
    loaded.value = true
    error.value = null
    offlineDb.putSnapshot(SNAPSHOT, s).catch(() => {})
    return s
  }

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
        .then(apply)
        .catch(async (e) => {
          // Offline: carry on as the server last said (a stale session is caught by the next
          // request that reaches it).
          const saved = isOfflineError(e) ? await offlineDb.getSnapshot<AuthStatus>(SNAPSHOT).catch(() => undefined) : undefined
          if (saved) {
            status.value = saved
            loaded.value = true
            error.value = null
            return saved
          }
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
    return apply(await authApi.setup(req))
  }

  async function login(password: string): Promise<AuthStatus> {
    return apply(await authApi.login(password))
  }

  async function logout(): Promise<void> {
    await authApi.logout()
    if (status.value) apply({ ...status.value, authenticated: !status.value.enabled })
  }

  async function updateSettings(req: AuthSettingsUpdate): Promise<AuthStatus> {
    return apply(await authApi.updateSettings(req))
  }

  function markUnauthenticated() {
    if (status.value) apply({ ...status.value, enabled: true, authenticated: false })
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
