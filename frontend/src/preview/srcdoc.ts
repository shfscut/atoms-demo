import type { Step } from '@/lib/types'
import monitor from './monitor.js?raw'
import tester from './tester.js?raw'

/** Forms are allowed so that their submit handlers run; the CSP stops them from sending anything. */
export const TEST_SANDBOX = 'allow-scripts allow-forms'
/** The visitor can also export files. Tests cannot, or they would fill the downloads folder. */
export const SANDBOX = `${TEST_SANDBOX} allow-downloads`

const CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  'img-src data: blob:',
  'media-src data: blob:',
  'font-src data:',
  "form-action 'none'",
].join('; ')

// Generated text travels as JSON without any "<", so it cannot close a tag or open a comment.
const literal = (value: unknown) => JSON.stringify(value).replaceAll('<', '\\u003c')

/** Builds the page of an app. With `steps`, the page also tests itself. */
export function buildSrcdoc(js: string, css: string, appData: Record<string, string>, steps?: Step[]): string {
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${CSP}">
<meta name="viewport" content="width=device-width,initial-scale=1">
</head><body><div id="root"></div>
<script>window.__APP_DATA__ = ${literal(appData)}</script>
<script>${monitor}</script>
${steps ? `<script>window.__TEST_STEPS__ = ${literal(steps)}</script>\n<script>${tester}</script>\n` : ''}<script>
for (const [tag, text] of ${literal([['style', css], ['script', js]])}) {
  const element = document.createElement(tag)
  element.textContent = text
  ;(tag === 'style' ? document.head : document.body).append(element)
}
</script></body></html>`
}
