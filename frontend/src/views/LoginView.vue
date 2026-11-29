<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const password = ref('')
const input = ref<HTMLInputElement | null>(null)
const busy = ref(false)
const error = ref<string | null>(null)

onMounted(() => input.value?.focus())

async function submit() {
  if (!password.value || busy.value) return
  busy.value = true
  error.value = null
  try {
    await auth.login(password.value)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    if (redirect.startsWith('/') && !redirect.startsWith('//')) {
      router.replace(redirect)
    } else {
      router.replace({ name: 'home' })
    }
  } catch (e) {
    error.value = (e as Error).message
    password.value = ''
    input.value?.focus()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="flex min-h-dvh items-center justify-center px-6 py-12">
    <form class="auth-panel w-full max-w-[380px]" @submit.prevent="submit">
      <div class="font-display text-[22px] leading-none text-accent">Alexandria</div>
      <h1 class="page-title font-display mt-5 text-[32px] font-normal leading-[1.1] text-ink">
        Sign in
      </h1>

      <label class="mt-6 flex flex-col gap-1">
        <span class="label-caps">Password</span>
        <input
          ref="input"
          v-model="password"
          type="password"
          class="field text-[14px]"
          autocomplete="current-password"
          required
        />
      </label>

      <p v-if="error" class="mt-4 text-[13px] text-danger" role="alert">{{ error }}</p>

      <div class="mt-7 flex items-center gap-4">
        <button type="submit" class="btn btn-primary" :disabled="!password || busy">
          {{ busy ? 'Signing in…' : 'Sign in' }}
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
</style>
