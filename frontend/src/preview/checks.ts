import type { AppMessage, Check, Checklist, CheckResult, Step } from '@/lib/types'
import { buildSrcdoc, TEST_SANDBOX } from './srcdoc'

const PAGE_MS = 25_000 // One page load with its steps.

/** The functional tests saved with a version, or none if there are no usable ones. */
export function readChecklist(files: Record<string, string>): Check[] {
  try {
    return (JSON.parse(files['/TESTS.json'] ?? '{}') as Checklist).checks ?? []
  } catch {
    return []
  }
}

/** Splits steps where the page is reloaded, because every load needs a frame of its own. */
export function splitAtReloads(steps: Step[]): Step[][] {
  const pages: Step[][] = [[]]
  for (const step of steps) {
    if (step.action === 'reload') pages.push([])
    else pages.at(-1)!.push(step)
  }
  return pages
}

interface PageResult { detail: string; data: Record<string, string> }

function runPage(html: string, signal: AbortSignal): Promise<PageResult> {
  return new Promise((resolve, reject) => {
    const frame = document.createElement('iframe')
    frame.setAttribute('sandbox', TEST_SANDBOX)
    frame.setAttribute('aria-hidden', 'true')
    frame.tabIndex = -1
    // It has to count as visible, or games stand still: browsers stop the animation frames of a page that is off-screen,
    // not displayed or, in Chrome, fully transparent. So it is only almost transparent.
    frame.style.cssText = 'position:fixed;left:0;top:0;width:1280px;height:800px;border:0;opacity:0.01;pointer-events:none;z-index:-1'
    frame.srcdoc = html
    const finish = (settle: () => void) => {
      clearTimeout(timer)
      window.removeEventListener('message', onMessage)
      signal.removeEventListener('abort', onAbort)
      frame.remove()
      settle()
    }
    const onAbort = () => finish(() => reject(signal.reason))
    const onMessage = (event: MessageEvent<AppMessage>) => {
      if (event.source !== frame.contentWindow || event.data?.source !== 'atoms-app') return
      const message = event.data
      if (message.type === 'error') finish(() => resolve({ detail: `应用崩溃了：${message.name}: ${message.message}`, data: {} }))
      else if (message.type === 'tested') finish(() => resolve({ detail: String(message.detail), data: message.data }))
    }
    const timer = setTimeout(() => finish(() => resolve({ detail: '测试超时，应用没有响应', data: {} })), PAGE_MS)
    window.addEventListener('message', onMessage)
    signal.addEventListener('abort', onAbort)
    document.body.append(frame)
  })
}

/** Waits while the page is in the background, where timers are too slow for a fair test. */
function shown(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (!document.hidden) return resolve()
    const onChange = () => {
      if (document.hidden) return
      document.removeEventListener('visibilitychange', onChange)
      resolve()
    }
    document.addEventListener('visibilitychange', onChange)
    signal.addEventListener('abort', () => {
      document.removeEventListener('visibilitychange', onChange)
      reject(signal.reason)
    })
  })
}

async function runCheck(check: Check, js: string, css: string, signal: AbortSignal): Promise<CheckResult> {
  for (;;) {
    await shown(signal)
    let hidden = false
    const onChange = () => (hidden ||= document.hidden)
    document.addEventListener('visibilitychange', onChange)
    try {
      let data: Record<string, string> = {}
      let detail = ''
      for (const steps of splitAtReloads(check.steps)) {
        ;({ detail, data } = await runPage(buildSrcdoc(js, css, data, steps), signal))
        if (detail || hidden) break
      }
      if (!hidden) return { ok: !detail, detail }
    } finally {
      document.removeEventListener('visibilitychange', onChange)
    }
  }
}

/** Runs the tests one after the other, each in a fresh app that shares nothing with the one the visitor uses. */
export async function runChecks(checks: Check[], js: string, css: string, signal: AbortSignal): Promise<CheckResult[]> {
  const results: CheckResult[] = []
  for (const check of checks) {
    signal.throwIfAborted()
    results.push(await runCheck(check, js, css, signal))
  }
  return results
}
