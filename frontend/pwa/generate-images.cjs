// Renders the app icons (public/icons/) and the iOS launch screens (public/splash/) with
// Chromium, so they use the app's own EB Garamond. Run after changing the artwork or
// pwa/splash-devices.json:
//
//   node pwa/generate-images.cjs
//
// Needs Playwright with Chromium (not a project dependency: `npx playwright install chromium`
// on a machine that lacks it). With ImageMagick installed, launch screens are reduced to a small
// palette (they are two flat colours and antialiased type: ~10x smaller, no visible change).
// The output is committed; the build does not run this.
const { chromium } = require('playwright')
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const root = path.resolve(__dirname, '..')
const fonts = path.join(root, 'public/fonts')
const { devices } = JSON.parse(fs.readFileSync(path.join(__dirname, 'splash-devices.json'), 'utf8'))

const GROUND = '#F3EADA'
const ACCENT = '#7F2A33'
const ON_ACCENT = '#FBF5EC'
const fontFace = `@font-face{font-family:G;src:url(file://${fonts}/eb-garamond-latin-wght-normal.woff2) format('woff2-variations');font-weight:400 800}
html,body{margin:0;overflow:hidden}`

/** Square icon: parchment "A" over a short rule, on oxblood. `scale` < 1 keeps a maskable safe zone. */
const icon = (size, scale) => `<!doctype html><style>${fontFace}
.i{width:${size}px;height:${size}px;background:${ACCENT};display:flex;align-items:center;justify-content:center;position:relative}
.g{font-family:G;font-weight:500;color:${ON_ACCENT};font-size:${size * 0.62 * scale}px;line-height:1;transform:translateY(${-size * 0.02 * scale}px)}
.r{position:absolute;left:50%;transform:translateX(-50%);width:${size * 0.3 * scale}px;height:${Math.max(1, size * 0.008)}px;background:${ON_ACCENT};opacity:.55;top:${size * (0.5 + 0.25 * scale)}px}
</style><div class="i"><span class="g">A</span><span class="r"></span></div>`

/** Launch screen: the oxblood wordmark over a hairline on parchment, like the sidebar's. */
const splash = (w, h) => {
  const size = Math.round(Math.min(w, h) * (Math.min(w, h) >= 700 ? 0.075 : 0.105))
  return `<!doctype html><style>${fontFace}
.s{width:${w}px;height:${h}px;background:${GROUND};display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${size * 0.32}px}
.g{font-family:G;font-weight:400;color:${ACCENT};font-size:${size}px;line-height:1;font-size-adjust:.46}
.r{width:${size * 1.1}px;height:1px;background:${ACCENT};opacity:.6}
</style><div class="s"><span class="g">Alexandria</span><span class="r"></span></div>`
}

function shrink(file) {
  try {
    execFileSync('convert', [file, '-colors', '32', `PNG8:${file}`], { stdio: 'ignore' })
  } catch {
    /* ImageMagick missing: keep Chromium's PNG */
  }
}

async function shoot(page, html, width, height, file) {
  await page.setViewportSize({ width, height })
  await page.setContent(html)
  await page.evaluate(() => document.fonts.ready)
  fs.mkdirSync(path.dirname(file), { recursive: true })
  await page.screenshot({ path: file })
}

;(async () => {
  const browser = await chromium.launch()
  for (const [name, size, scale] of [
    ['apple-touch-icon.png', 180, 1],
    ['icon-192.png', 192, 1],
    ['icon-512.png', 512, 1],
    ['icon-maskable-512.png', 512, 0.8],
  ]) {
    const page = await browser.newPage({ deviceScaleFactor: 1 })
    await shoot(page, icon(size, scale), size, size, path.join(root, 'public/icons', name))
    await page.close()
  }
  const out = path.join(root, 'public/splash')
  fs.rmSync(out, { recursive: true, force: true })
  for (const d of devices) {
    const page = await browser.newPage({ deviceScaleFactor: d.ratio })
    const sizes = [[d.width, d.height]]
    if (d.landscape) sizes.push([d.height, d.width])
    for (const [w, h] of sizes) {
      const file = path.join(out, `${w * d.ratio}x${h * d.ratio}.png`)
      await shoot(page, splash(w, h), w, h, file)
      shrink(file)
    }
    await page.close()
  }
  await browser.close()
})()
