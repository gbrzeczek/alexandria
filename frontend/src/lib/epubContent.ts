// Book documents are shown in an iframe that must allow scripts: WebKit (Safari, every iOS
// browser) does not deliver events to listeners in a document that may not run scripts, so the
// reader's swipes, taps and keys would never arrive. The book's own scripts still never run:
// each chapter is stripped of them here before it is rendered, and a Content Security Policy
// forbids any that slipped through (SPEC §3.6).

export const BOOK_CSP = "script-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; worker-src 'none'"

const ACTIVE_ELEMENTS = 'script, iframe, frame, frameset, object, embed, applet, portal, meta[http-equiv="refresh" i]'
const URL_ATTRIBUTES = new Set(['href', 'src', 'xlink:href', 'action', 'formaction', 'data'])

/** Remove scripts, embedded frames and inline handlers from a chapter, then pin the CSP. */
export function neutralizeScripts(doc: Document): void {
  const root = doc.documentElement
  if (!root) return
  for (const el of Array.from(doc.querySelectorAll(ACTIVE_ELEMENTS))) el.remove()
  for (const el of Array.from(doc.getElementsByTagName('*'))) {
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase()
      const scriptUrl = URL_ATTRIBUTES.has(name) && /^\s*(javascript|vbscript|data\s*:\s*text\/html)/i.test(attr.value)
      if (name.startsWith('on') || scriptUrl) el.removeAttributeNode(attr)
    }
  }
  const ns = root.namespaceURI
  let head: Element | null = doc.querySelector('head')
  if (!head) {
    const created = ns ? doc.createElementNS(ns, 'head') : doc.createElement('head')
    root.insertBefore(created, root.firstChild)
    head = created
  }
  const meta = ns ? doc.createElementNS(ns, 'meta') : doc.createElement('meta')
  meta.setAttribute('http-equiv', 'Content-Security-Policy')
  meta.setAttribute('content', BOOK_CSP)
  head.insertBefore(meta, head.firstChild)
}
