import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import type { Plugin } from 'vite'
import { splashLinks } from './splash'

/**
 * Emits `sw.js` (from pwa/sw.js) on `vite build`, with the bundle's files to precache and a
 * version derived from their content hashes: each deploy ships a byte-different worker, which
 * the browser installs and which drops the previous build's cache.
 */
export function serviceWorker(): Plugin {
  const template = new URL('./sw.js', import.meta.url)
  return {
    name: 'alexandria:service-worker',
    apply: 'build',
    enforce: 'post',
    generateBundle(_options, bundle) {
      const files = Object.keys(bundle)
        .filter((f) => f.startsWith('assets/') && !f.endsWith('.map'))
        .sort()
      const version = createHash('sha256').update(files.join('\n')).digest('hex').slice(0, 12)
      // Fonts (the UI's and the reader's) and the manifest, so the app looks right the first time
      // it starts offline.
      const fonts = readdirSync(new URL('../public/fonts/', import.meta.url))
        .filter((f) => f.endsWith('.woff2') || f.endsWith('.css'))
        .sort()
        .map((f) => `/fonts/${f}`)
      const staticUrls = [...fonts, '/manifest.webmanifest', '/favicon.svg']
      const source = readFileSync(template, 'utf8')
        .replace('__BUILD_VERSION__', version)
        .replace('__PRECACHE_URLS__', JSON.stringify(files.map((f) => `/${f}`)))
        .replace('__STATIC_URLS__', JSON.stringify(staticUrls))
      this.emitFile({ type: 'asset', fileName: 'sw.js', source })
    },
  }
}

/** iOS launch screens: one `apple-touch-startup-image` per device size (pwa/splash-devices.json). */
export function launchScreens(): Plugin {
  return {
    name: 'alexandria:launch-screens',
    transformIndexHtml(html) {
      return html.replace('<!-- ios-launch-screens -->', splashLinks())
    },
  }
}
