<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import type { AuthMode } from '@/api'
import InfoTip from '@/components/InfoTip.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const router = useRouter()

const mode = ref<AuthMode>(auth.lockedByEnv && auth.status?.mode === 'password' ? 'password' : 'password')
const password = ref('')
const confirm = ref('')
const saving = ref(false)
const error = ref<string | null>(null)

const passwordRequired = computed(() => auth.lockedByEnv && auth.status?.mode === 'password')
const canSubmit = computed(() => {
  if (saving.value) return false
  if (mode.value === 'none') return true
  return password.value.length >= 8 && password.value === confirm.value
})

async function submit() {
  error.value = null
  if (mode.value === 'password') {
    if (password.value.length < 8) {
      error.value = 'Password must be at least 8 characters.'
      return
    }
    if (password.value !== confirm.value) {
      error.value = 'Passwords do not match.'
      return
    }
  }
  saving.value = true
  try {
    await auth.setup({ mode: mode.value, password: mode.value === 'password' ? password.value : null })
    router.replace({ name: 'home' })
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="flex min-h-dvh items-center justify-center px-6 py-12">
    <form class="auth-panel w-full max-w-[440px]" @submit.prevent="submit">
      <div class="font-display text-[22px] leading-none text-accent">Alexandria</div>
      <h1 class="page-title font-display mt-5 text-[32px] font-normal leading-[1.1] text-ink">
        First-run setup
      </h1>
      <p class="mt-4 text-[14px] leading-relaxed text-ink-muted">
        Choose how you want to protect access to your libraries. You can change this later in Settings.
      </p>

      <div class="mt-6 flex flex-col gap-3" role="radiogroup" aria-label="Access protection">
        <label class="mode-option" :class="{ 'is-selected': mode === 'password' }">
          <input v-model="mode" type="radio" value="password" class="mt-0.5 accent-accent" />
          <span class="flex-1">
            <span class="block text-[14px] font-medium text-ink">Protect with a password</span>
            <span class="mt-0.5 block text-[13px] text-ink-muted">
              Sign in once per browser (30-day session).
            </span>
          </span>
        </label>

        <label
          v-if="!passwordRequired"
          class="mode-option"
          :class="{ 'is-selected': mode === 'none' }"
        >
          <input v-model="mode" type="radio" value="none" class="mt-0.5 accent-accent" />
          <span class="flex-1">
            <span class="flex items-center gap-1 text-[14px] font-medium text-ink">
              No authentication
              <InfoTip
                label="About no authentication"
                text="Recommended only when Alexandria is reachable solely on a private Tailscale tailnet or home LAN."
              />
            </span>
            <span class="mt-0.5 block text-[13px] text-ink-muted">
              For private Tailscale or LAN-only setups.
            </span>
          </span>
        </label>
      </div>

      <div v-if="mode === 'password'" class="mt-6 flex flex-col gap-4">
        <label class="flex flex-col gap-1">
          <span class="label-caps">Password</span>
          <input
            v-model="password"
            type="password"
            class="field text-[14px]"
            placeholder="At least 8 characters"
            autocomplete="new-password"
            minlength="8"
            required
          />
        </label>
        <label class="flex flex-col gap-1">
          <span class="label-caps">Confirm password</span>
          <input
            v-model="confirm"
            type="password"
            class="field text-[14px]"
            placeholder="Repeat password"
            autocomplete="new-password"
            minlength="8"
            required
          />
        </label>
      </div>

      <p v-if="error" class="mt-4 text-[13px] text-danger" role="alert">{{ error }}</p>

      <div class="mt-7 flex items-center gap-4">
        <button type="submit" class="btn btn-primary" :disabled="!canSubmit">
          {{ saving ? 'Saving…' : mode === 'password' ? 'Set password & continue' : 'Continue without password' }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.auth-panel {
  background: var(--color-ground-raised);
  border: 0.5px solid var(--color-line);
  border-radius: var(--radius-panel);
  padding: 32px 32px 30px;
}
.page-title {
  position: relative;
  padding-bottom: 6px;
}
.page-title::after {
  content: '';
  position: absolute;
  left: 0;
  bottom: 0;
  width: 36px;
  height: 1px;
  background: var(--color-accent);
}
.mode-option {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 14px;
  border: 0.5px solid var(--color-line);
  border-radius: var(--radius-control);
  cursor: pointer;
  transition: border-color var(--duration-hover) var(--ease-calm);
}
.mode-option.is-selected {
  border-color: var(--color-accent);
}
</style>
