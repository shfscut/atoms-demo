import { JSDOM } from 'jsdom'
import { expect, test } from 'vitest'
import { buildSrcdoc, SANDBOX, TEST_SANDBOX } from './srcdoc'

test('nothing in the app can end the script early', () => {
  const tricky = '</script><!--<script>'
  const html = buildSrcdoc(`window.result = ${JSON.stringify(tricky)}`, `.a::after{content:"</style>"}`, { k: tricky })
  const { window } = new JSDOM(html, { runScripts: 'dangerously' }) as any
  expect(window.result).toBe(tricky)
  expect(window.localStorage.getItem('k')).toBe(tricky)
  expect(window.document.querySelector('style').textContent).toBe('.a::after{content:"</style>"}')
  const stray = [...window.document.body.childNodes].filter((n: any) => n.nodeType !== 1 && n.textContent.trim())
  expect(stray).toEqual([])
})

test('monitor is ready and #root exists before the app runs', () => {
  const html = buildSrcdoc('window.seen = [typeof __reportError, !!document.getElementById("root")]', '', {})
  const { window } = new JSDOM(html, { runScripts: 'dangerously' }) as any
  expect(window.seen).toEqual(['function', true])
})

test('blocks the network', () => {
  const html = buildSrcdoc('', '', {})
  const csp = new JSDOM(html).window.document.querySelector('meta[http-equiv=Content-Security-Policy]')
  expect(csp?.getAttribute('content')).toBe(
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; form-action 'none'",
  )
})

test('forms work but the app stays isolated from this page', () => {
  // Without allow-forms the browser never fires "submit", so every form in a generated app would be dead.
  expect(TEST_SANDBOX.split(' ').sort()).toEqual(['allow-forms', 'allow-scripts'])
})

test('only the visitor can download files, not the tests in the background', () => {
  expect(SANDBOX.split(' ').sort()).toEqual(['allow-downloads', 'allow-forms', 'allow-scripts'])
  expect(TEST_SANDBOX).not.toContain('allow-downloads')
})
