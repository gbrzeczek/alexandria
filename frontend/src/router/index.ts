import { nextTick } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import { hasPendingUpdate } from '@/lib/pwa'
import { useAuthStore } from '@/stores/auth'
import LibraryView from '@/views/LibraryView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/setup',
      name: 'setup',
      component: () => import('@/views/SetupView.vue'),
      meta: { fullscreen: true, public: true },
    },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { fullscreen: true, public: true },
    },
    { path: '/', name: 'home', component: () => import('@/views/HomeView.vue') },
    { path: '/l/:slug', name: 'library', component: LibraryView },
    { path: '/l/:slug/favorites', name: 'favorites', component: LibraryView },
    { path: '/l/:slug/trash', name: 'trash', component: () => import('@/views/TrashView.vue') },
    { path: '/l/:slug/folder/:folderId(\\d+)', name: 'folder', component: LibraryView },
    {
      path: '/books/:id(\\d+)',
      name: 'book',
      component: () => import('@/views/BookDetailView.vue'),
    },
    {
      path: '/books/:id(\\d+)/read',
      name: 'reader',
      component: () => import('@/views/ReaderView.vue'),
      meta: { fullscreen: true },
    },
    { path: '/discover', name: 'discover', component: () => import('@/views/DiscoverView.vue') },
    // The installed app's share target (manifest `share_target`): ?title=&text=&url=
    { path: '/share', name: 'share', component: () => import('@/views/ShareView.vue') },
    { path: '/kindle', name: 'kindle', component: () => import('@/views/KindleView.vue') },
    { path: '/jobs', name: 'jobs', component: () => import('@/views/JobsView.vue') },
    { path: '/settings', name: 'settings', component: () => import('@/views/SettingsView.vue') },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/views/NotFoundView.vue') },
  ],
  scrollBehavior(to, from, saved) {
    if (to.hash) return { el: to.hash, top: 24, behavior: 'smooth' }
    if (saved) {
      // Let the kept-alive view re-attach before restoring the position.
      return new Promise((resolve) => requestAnimationFrame(() => resolve(saved)))
    }
    if (to.name === from.name && to.params.slug === from.params.slug && to.hash === from.hash) {
      return false
    }
    return { top: 0 }
  },
})

// A newer build took over in the background (installed apps stay open for days): load it on
// the next navigation, as a full page load, instead of mixing chunks from two builds.
router.beforeEach((to, from) => {
  if (from.matched.length > 0 && hasPendingUpdate()) {
    window.location.assign(to.fullPath)
    return false
  }
  return true
})

// Auth guard: enforce first-run setup and optional password login.
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.loaded) {
    try {
      await auth.load()
    } catch {
      // Server unreachable: let App.vue show the connection error.
      return true
    }
  }
  if (auth.setupRequired) {
    return to.name === 'setup' ? true : { name: 'setup' }
  }
  if (to.name === 'setup') {
    return { name: 'home' }
  }
  if (auth.enabled && !auth.authenticated) {
    return to.name === 'login'
      ? true
      : { name: 'login', query: to.fullPath !== '/' ? { redirect: to.fullPath } : undefined }
  }
  if (to.name === 'login') {
    return { name: 'home' }
  }
  return true
})

// View Transitions: crossfade the content area and morph the opened cover. The sidebar has
// its own transition name, so it stays put.
const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
let finishTransition: (() => void) | null = null

router.beforeResolve((to, from) => {
  if (!from.matched.length || to.path === from.path) return
  if (typeof document.startViewTransition !== 'function' || reduceMotion()) return
  return new Promise<void>((resolveNavigation) => {
    const transition = document.startViewTransition(
      () =>
        new Promise<void>((done) => {
          finishTransition = done
          resolveNavigation()
        }),
    )
    transition.ready.catch(() => {})
    transition.finished.catch(() => {})
  })
})

router.afterEach(async () => {
  if (!finishTransition) return
  const done = finishTransition
  finishTransition = null
  await nextTick()
  done()
})

router.onError(() => {
  finishTransition?.()
  finishTransition = null
})

export default router
