import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { watchRun } from './useRun'

class FakeSource extends EventTarget {
  static all: FakeSource[] = []
  static CLOSED = 2
  readyState = 1
  url: string
  constructor(url: string) {
    super()
    this.url = url
    FakeSource.all.push(this)
  }
  close() { this.readyState = 2 }
  send(seq: number, type: string, data: object = {}) {
    this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: String(seq) }))
  }
  fail(closed: boolean) {
    if (closed) this.readyState = 2
    this.dispatchEvent(new Event('error'))
  }
}
const last = () => FakeSource.all.at(-1)!

beforeEach(() => {
  vi.useFakeTimers()
  FakeSource.all = []
  vi.stubGlobal('EventSource', FakeSource)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('starts after the last known event and passes events on', () => {
  const seen: any[] = []
  watchRun('r1', 4, e => seen.push(e))
  expect(last().url).toBe('/api/runs/r1/events?after=4')
  last().send(5, 'error', { kind: 'build', name: '', message: 'm' })
  expect(seen).toEqual([{ seq: 5, type: 'error', data: { kind: 'build', name: '', message: 'm' } }])
})

test('reconnects from the last event after the server drops the connection', () => {
  const seen: number[] = []
  watchRun('r1', 0, e => seen.push(e.seq))
  last().send(1, 'status')
  last().fail(false)
  vi.advanceTimersByTime(60_000)
  expect(FakeSource.all).toHaveLength(1) // the browser retries this one itself
  last().fail(true)
  vi.advanceTimersByTime(2000)
  expect(FakeSource.all).toHaveLength(2)
  expect(last().url).toBe('/api/runs/r1/events?after=1')
})

test('stops after done and when cancelled', () => {
  const done = vi.fn()
  watchRun('r1', 0, done)
  last().send(1, 'done', { status: 'succeeded', reason: null })
  expect(last().readyState).toBe(2)
  const cancel = watchRun('r2', 0, done)
  last().fail(true)
  cancel()
  vi.advanceTimersByTime(60_000)
  expect(FakeSource.all).toHaveLength(2)
})
