import { JSDOM } from 'jsdom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import source from './monitor.js?raw'

let dom: JSDOM
let sent: any[]

function install(data: Record<string, string> = {}) {
  dom = new JSDOM('<div id="root"></div>', { runScripts: 'outside-only' })
  sent = []
  const w = dom.window as any
  w.__APP_DATA__ = data
  w.setTimeout = setTimeout
  Object.defineProperty(w, 'parent', { value: { postMessage: (m: any) => sent.push(JSON.parse(JSON.stringify(m))) } })
  w.eval(source)
  return w
}
const errors = () => sent.filter(m => m.type === 'error')
const raise = (w: any, error: unknown, message = 'Uncaught') => w.dispatchEvent(new w.ErrorEvent('error', { message, error }))

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

test('reports the error object when the event message is empty of detail', () => {
  const w = install()
  raise(w, new w.TypeError('x is not a function'))
  expect(errors()).toHaveLength(1)
  expect(errors()[0]).toMatchObject({ source: 'atoms-app', name: 'TypeError', message: 'x is not a function' })
  expect(errors()[0].stack).toContain('x is not a function')
})

test('reports values that are not errors', () => {
  const w = install()
  const cyclic: any = { a: 1 }
  cyclic.self = cyclic
  for (const value of ['x', null, { code: 7 }, cyclic]) w.__reportError(value)
  expect(errors().map(e => e.message)).toEqual(['x', 'null', '{"code":7}', '[object Object]'])
  expect(errors().every(e => e.name === 'Error')).toBe(true)
})

test('survives an error whose fields throw', () => {
  const w = install()
  w.__reportError({ get message() { throw new Error('no') } })
  expect(errors()).toHaveLength(1)
})

test('falls back to the event message when there is no error object', () => {
  const w = install()
  raise(w, undefined, 'Script error.')
  expect(errors()[0].message).toBe('Script error.')
})

test('truncates long errors', () => {
  const w = install()
  w.__reportError(new w.Error('m'.repeat(100_000)))
  expect(errors()[0].message.length).toBe(1000)
  expect(errors()[0].stack.length).toBe(3000)
})

test('reports unhandled promise rejections', () => {
  const w = install()
  const event = new w.Event('unhandledrejection')
  event.reason = new w.Error('later')
  w.dispatchEvent(event)
  expect(errors()[0].message).toBe('later')
})

test('ignores harmless browser noise', () => {
  const w = install()
  raise(w, undefined, 'ResizeObserver loop completed with undelivered notifications.')
  expect(errors()).toEqual([])
})

test('stops after 20 errors', () => {
  const w = install()
  for (let i = 0; i < 50; i++) w.__reportError(new w.Error(String(i)))
  expect(errors()).toHaveLength(20)
})

test('reports whether anything was rendered', () => {
  const w = install()
  w.__reportLoaded()
  vi.runAllTimers()
  expect(sent.at(-1)).toEqual({ source: 'atoms-app', type: 'loaded', empty: true })
  w.document.getElementById('root').innerHTML = '<p></p>'
  w.__reportLoaded()
  vi.runAllTimers()
  expect(sent.at(-1).empty).toBe(false)
})

test('localStorage behaves like the real one and reports changes', () => {
  const w = install({ best: '3' })
  const s = w.localStorage
  expect(s.getItem('best')).toBe('3')
  expect(s.getItem('none')).toBeNull()
  s.setItem('n', 5)
  s.extra = 'e'
  expect([s.getItem('n'), s.n, s.extra, s.length, s.key(0), s.key(9)]).toEqual(['5', '5', 'e', 3, 'best', null])
  expect(Object.keys(s)).toEqual(['best', 'n', 'extra'])
  s.removeItem('best')
  vi.runAllTimers()
  expect(sent.at(-1)).toEqual({ source: 'atoms-app', type: 'storage', data: { n: '5', extra: 'e' } })
  s.clear()
  expect(s.length).toBe(0)
  vi.runAllTimers()
  expect(sent.at(-1).data).toEqual({})
})

test('localStorage enforces a quota and keeps the old value', () => {
  const w = install()
  w.localStorage.setItem('a', 'old')
  let caught: any
  try { w.localStorage.setItem('a', 'x'.repeat(256 * 1024)) } catch (e) { caught = e }
  expect(caught.name).toBe('QuotaExceededError')
  expect(w.localStorage.getItem('a')).toBe('old')
})

test('sessionStorage works but is not saved', () => {
  const w = install()
  w.sessionStorage.setItem('a', '1')
  vi.runAllTimers()
  expect(w.sessionStorage.getItem('a')).toBe('1')
  expect(sent).toEqual([])
})

test('provides randomUUID on pages without HTTPS, where browsers leave it out', () => {
  dom = new JSDOM('<div id="root"></div>', { runScripts: 'outside-only' })
  const w = dom.window as any
  Object.defineProperty(w, 'crypto', { value: { getRandomValues: (a: Uint8Array<ArrayBuffer>) => crypto.getRandomValues(a) } })
  w.eval(source)
  const ids = [w.crypto.randomUUID(), w.crypto.randomUUID()]
  for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  expect(ids[0]).not.toBe(ids[1])
})
