import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'
import { launchScreens, serviceWorker } from './pwa/plugin'

export default defineConfig({
  plugins: [vue(), tailwindcss(), serviceWorker(), launchScreens()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5173,
    // ALEXANDRIA_API_URL points the dev proxy at another backend (e.g. a second checkout).
    proxy: { '/api': process.env.ALEXANDRIA_API_URL ?? 'http://127.0.0.1:8000' },
  },
  test: {
    environment: 'node',
  },
})
