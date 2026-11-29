/** Deterministic placeholder cover styling until Milestone 3 extracts real covers. */

const PALETTES: [string, string, string][] = [
  // [background, ornament, text]
  ['#3d405b', '#f2cc8f', '#f4f1de'],
  ['#14213d', '#e5989b', '#f8edeb'],
  ['#2a6f68', '#f4f1de', '#f4f1de'],
  ['#6b4226', '#e9c46a', '#fdf0d5'],
  ['#264653', '#e76f51', '#f1faee'],
  ['#5e503f', '#c6ac8f', '#eae0d5'],
  ['#1b4332', '#d8f3dc', '#d8f3dc'],
  ['#9c6644', '#ede0d4', '#fffaf3'],
  ['#3a2e39', '#f4d58d', '#f6efe6'],
  ['#355070', '#eaac8b', '#fbf4ec'],
  ['#7f2a33', '#f1dac4', '#fbf5ec'],
  ['#2b2d42', '#8d99ae', '#edf2f4'],
]

export type Ornament = 'band' | 'sun' | 'frame' | 'arch' | 'rule'
const ORNAMENTS: Ornament[] = ['band', 'sun', 'frame', 'arch', 'rule']

function hash(text: string): number {
  let h = 2166136261
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

export interface PlaceholderStyle {
  background: string
  ornamentColor: string
  textColor: string
  ornament: Ornament
}

export function placeholderFor(seed: string): PlaceholderStyle {
  const h = hash(seed)
  const [background, ornamentColor, textColor] = PALETTES[h % PALETTES.length]!
  return { background, ornamentColor, textColor, ornament: ORNAMENTS[(h >>> 8) % ORNAMENTS.length]! }
}
