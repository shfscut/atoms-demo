import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createVerifier } from './verifier'

let onResult: ReturnType<typeof vi.fn<(r: unknown) => void>>
const crash = { name: 'TypeError', message: 'x', stack: '' }

beforeEach(() => {
  vi.useFakeTimers()
  onResult = vi.fn()
})
afterEach(() => void vi.useRealTimers())

test('ok after three quiet seconds', () => {
  const v = createVerifier({ onResult })
  vi.advanceTimersByTime(9000)
  v.loaded(false)
  vi.advanceTimersByTime(2999)
  expect(onResult).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1)
  expect(onResult).toHaveBeenCalledExactlyOnceWith({ result: 'ok' })
})

test('error before or after loading', () => {
  for (const load of [false, true]) {
    onResult.mockClear()
    const v = createVerifier({ onResult })
    if (load) v.loaded(false)
    v.error(crash)
    v.error(crash)
    vi.advanceTimersByTime(60_000)
    expect(onResult).toHaveBeenCalledExactlyOnceWith({ result: 'error', error: { kind: 'runtime', ...crash } })
  }
})

test('blank page is an error', () => {
  createVerifier({ onResult }).loaded(true)
  expect(onResult).toHaveBeenCalledExactlyOnceWith({
    result: 'error',
    error: { kind: 'blank', name: '白屏', message: '应用加载后页面是空白的', stack: '' },
  })
})

test('no signal after ten seconds', () => {
  createVerifier({ onResult })
  vi.advanceTimersByTime(9999)
  expect(onResult).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1)
  expect(onResult).toHaveBeenCalledExactlyOnceWith({ result: 'no_signal' })
})

test('time does not count while paused', () => {
  const v = createVerifier({ onResult })
  v.loaded(false)
  vi.advanceTimersByTime(1000)
  v.pause()
  v.pause()
  vi.advanceTimersByTime(60_000)
  expect(onResult).not.toHaveBeenCalled()
  v.resume()
  vi.advanceTimersByTime(1999)
  expect(onResult).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1)
  expect(onResult).toHaveBeenCalledExactlyOnceWith({ result: 'ok' })
})

test('loading while paused starts the quiet period on resume', () => {
  const v = createVerifier({ onResult })
  v.pause()
  v.loaded(false)
  vi.advanceTimersByTime(60_000)
  v.resume()
  vi.advanceTimersByTime(3000)
  expect(onResult).toHaveBeenCalledExactlyOnceWith({ result: 'ok' })
})

test('dispose cancels', () => {
  createVerifier({ onResult }).dispose()
  vi.advanceTimersByTime(60_000)
  expect(onResult).not.toHaveBeenCalled()
})
