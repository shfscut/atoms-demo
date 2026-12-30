import type { AppError, Report } from '@/lib/types'

interface Options {
  onResult(report: Report): void
  quietMs?: number
  silentMs?: number
}

/** Decides from the app's signals whether it runs. Reports once. Paused time does not count. */
export function createVerifier({ onResult, quietMs = 3000, silentMs = 10_000 }: Options) {
  let outcome: Report = { result: 'no_signal' }
  let left = silentMs
  let startedAt = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let paused = false
  let finished = false

  const finish = (report: Report) => {
    if (finished) return
    dispose()
    onResult(report)
  }
  const run = () => {
    clearTimeout(timer)
    startedAt = Date.now()
    timer = setTimeout(() => finish(outcome), left)
  }
  const dispose = () => {
    finished = true
    clearTimeout(timer)
  }
  run()

  return {
    loaded(empty: boolean) {
      if (finished) return
      if (empty)
        return finish({
          result: 'error',
          error: { kind: 'blank', name: '白屏', message: '应用加载后页面是空白的', stack: '' },
        })
      outcome = { result: 'ok' }
      left = quietMs
      if (!paused) run()
    },
    error: (error: AppError) => finish({ result: 'error', error: { kind: 'runtime', ...error } }),
    pause() {
      if (paused || finished) return
      paused = true
      clearTimeout(timer)
      left -= Date.now() - startedAt
    },
    resume() {
      if (!paused || finished) return
      paused = false
      run()
    },
    dispose,
  }
}
export type Verifier = ReturnType<typeof createVerifier>
