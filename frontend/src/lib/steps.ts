import { isActive } from './project'
import type { Run, Version } from './types'

export interface Line { state: 'ok' | 'run' | 'bad'; text: string; code?: string; detail?: string }
export interface Block { who: string; note: string; lines: Line[]; reply?: string }

const FILE_ACTIONS: Record<string, string> = { write: '写入', edit: '修改', delete: '删除' }
const fileName = (path: string) => path.split('/').at(-1)

const SPEC_RESULTS: Record<string, Line> = {
  spec: { state: 'ok', text: '写好需求文档', code: 'SPEC.md' },
  unchanged: { state: 'ok', text: '需求文档无需更新' },
  failed: { state: 'bad', text: '需求文档暂时没写成，直接开始开发' },
}

export const MAX_REPAIRS = 3

const describeError = ({ kind, name, message }: { kind: string; name: string; message: string }) =>
  kind === 'build' || !name ? message : `${name}: ${message}`

/** The most recent error of a run, or null if nothing went wrong. */
export function lastError(run: Run): string | null {
  const event = run.events.findLast(e => e.type === 'error')
  return event?.type === 'error' ? describeError(event.data) : null
}

/** The spec written in this run, which no version contains until the code is done. */
export function draftSpec(run: Run): string | null {
  const event = run.events.findLast(e => e.type === 'step' && e.data.content)
  return event?.type === 'step' ? (event.data.content ?? null) : null
}

/** Turns a run's events into what the chat shows. A version may have been verified after its run had ended. */
export function describeRun(run: Run, versions: Version[] = []): Block[] {
  const blocks: Block[] = []
  const block = () => {
    if (!blocks.length && run.kind === 'break') blocks.push({ who: '演示', note: '人为破坏', lines: [] })
    else if (!['Alex', '演示'].includes(blocks.at(-1)?.who ?? '')) blocks.push({ who: 'Alex', note: '工程师', lines: [] })
    return blocks.at(-1)!
  }
  const add = (state: Line['state'], text: string, code?: string) => {
    const { lines } = block()
    if (!lines.some(l => l.text === text && l.code === code)) lines.push(code ? { state, text, code } : { state, text })
  }

  let writingSpec = false
  const emma = (action: string) => {
    writingSpec = action === 'start'
    if (writingSpec) {
      // She works before Alex, whose block the "working" status has just opened.
      if (blocks.at(-1)?.lines.length === 0) blocks.pop()
      blocks.push({ who: 'Emma', note: '产品经理', lines: [] })
    } else blocks.at(-1)!.lines.push(SPEC_RESULTS[action])
  }

  for (const event of run.events) {
    if (event.type === 'status' && event.data.status === 'working') {
      const count = event.data.repair_count
      const note = count ? `工程师 · 第 ${count} 次修复，最多 ${MAX_REPAIRS} 次` : '工程师'
      blocks.push({ who: 'Alex', note, lines: [] })
    } else if (event.type === 'error') {
      const detail = describeError(event.data)
      if (event.data.kind === 'build') block().lines.push({ state: 'bad', text: '打包没有通过', detail })
      else blocks.push({ who: '浏览器', note: '自动检测', lines: [{ state: 'bad', text: '应用崩溃了', detail }] })
    } else if (event.type === 'step' && event.data.agent === 'emma') {
      emma(event.data.action)
    } else if (event.type === 'step') {
      const { action, path } = event.data
      if (action === 'read') add('ok', '读取现有代码')
      else if (action === 'build') add('ok', '检查代码')
      else if (FILE_ACTIONS[action]) add('ok', FILE_ACTIONS[action], fileName(path))
    } else if (event.type === 'version') {
      const { id, number, source } = event.data
      const verifiedLater = event.data.status === 'unverified' && versions.some(v => v.id === id && v.status === 'ok')
      const status = verifiedLater ? 'ok' : event.data.status
      if (source === 'break' && status === 'pending') add('ok', `故意改坏代码，生成版本 ${number}`)
      else if (source === 'break' && status === 'ok') add('ok', `版本 ${number} 没有崩溃，换一种方式`)
      else if (status === 'pending') add('ok', '打包通过')
      else if (status === 'ok') add('ok', `运行正常，已生成版本 ${number}`)
      else if (status === 'unverified') add('bad', `版本 ${number} 还没验证完，打开预览时会自动继续`)
    } else if (event.type === 'message') {
      block().reply = event.data.content
    } else if (event.type === 'done') {
      if (event.data.status === 'stopped') add('bad', '已停止')
      else if (event.data.reason) add('bad', event.data.reason)
    }
  }

  if (writingSpec && isActive(run)) blocks.at(-1)!.lines.push({ state: 'run', text: '正在写需求文档' })
  else if (isActive(run))
    add('run', { queued: '排队中', working: run.repair_count ? '正在修复' : '正在写代码', building: '正在打包', verifying: '正在浏览器里试运行' }[run.status as 'queued'])
  return blocks
}
