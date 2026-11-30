import { readFileSync } from 'node:fs'

interface Device {
  name: string
  width: number
  height: number
  ratio: number
  landscape?: boolean
}

export interface Splash {
  /** Path under public/, e.g. "splash/1290x2796.png". */
  file: string
  /** The device's portrait size in CSS px (iOS reports it in either orientation). */
  width: number
  height: number
  ratio: number
  orientation: 'portrait' | 'landscape'
}

/** Every launch image, from pwa/splash-devices.json (shared with pwa/generate-images.cjs). */
export function splashes(): Splash[] {
  const { devices } = JSON.parse(readFileSync(new URL('./splash-devices.json', import.meta.url), 'utf8')) as {
    devices: Device[]
  }
  return devices.flatMap((d) => {
    const portrait: Splash = {
      file: `splash/${d.width * d.ratio}x${d.height * d.ratio}.png`,
      width: d.width,
      height: d.height,
      ratio: d.ratio,
      orientation: 'portrait',
    }
    if (!d.landscape) return [portrait]
    const landscape: Splash = {
      ...portrait,
      file: `splash/${d.height * d.ratio}x${d.width * d.ratio}.png`,
      orientation: 'landscape',
    }
    return [portrait, landscape]
  })
}

/** `<link rel="apple-touch-startup-image">` for each launch image. `device-width` and
 *  `device-height` stay the portrait size in both orientations; `orientation` tells them apart. */
export function splashLinks(): string {
  return splashes()
    .map((s) => {
      const media =
        `(device-width: ${s.width}px) and (device-height: ${s.height}px) and ` +
        `(-webkit-device-pixel-ratio: ${s.ratio}) and (orientation: ${s.orientation})`
      return `<link rel="apple-touch-startup-image" media="${media}" href="/${s.file}" />`
    })
    .join('\n    ')
}
