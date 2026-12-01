/** Web clips (SPEC §3.11): finding links in pasted text. */

const URL_RE = /https?:\/\/[^\s<>"'“”‘’«»]+/gi
const TRAILING = /[.,;:!?…]+$/

function trimUrl(raw: string): string {
  let url = raw.replace(TRAILING, '')
  // A link in parentheses ("see (https://x.example/a)") ends before the closing one, unless the
  // URL has its own opening parenthesis (Wikipedia: /wiki/Foo_(bar)).
  for (const [open, close] of [
    ['(', ')'],
    ['[', ']'],
  ] as const) {
    while (url.endsWith(close) && url.split(open).length <= url.split(close).length - 1) {
      url = url.slice(0, -1).replace(TRAILING, '')
    }
  }
  return url
}

/** Every distinct http(s) link in `text`, in order (a pasted message, several lines, …). */
export function extractUrls(text: string): string[] {
  const found = (text.match(URL_RE) ?? []).map(trimUrl).filter((u) => {
    try {
      return !!new URL(u).hostname
    } catch {
      return false
    }
  })
  return [...new Set(found)]
}

/** `https://www.example.com/a/b` → `example.com`. */
export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}
