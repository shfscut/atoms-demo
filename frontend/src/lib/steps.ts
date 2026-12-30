import { isActive } from './project'
import type { Run } from './types'

export interface Line { state: 'ok' | 'run' | 'bad'; text: string; code?: string }
export interface Block { who: string; note: string; lines: Line[]; reply?: string }

const FILE_ACTIONS: Record<string, string> = { write: '写入', edit: '修改', delete: '删除' }
const fileName = (path: string) => path.split('/').at(-1)

/** Turns a run's events into what the chat shows. */
export function describeRun(run: Run): Block[] {
  const blocks: Block[] = []
  const block = () => {
    if (!blocks.length) blocks.push({ who: 'Alex', note: '工程师', lines: [] })
    return blocks.at(-1)!
  }
  const add = (state: Line['state'], text: string, code?: string) => {
    const { lines } = block()
    if (!lines.some(l => l.text === text && l.code === code)) lines.push(code ? { state, text, code } : { state, text })
  }

  for (const event of run.events) {
    if (event.type === 'status' && event.data.status === 'working') {
      blocks.push({ who: 'Alex', note: '工程师', lines: [] })
    } else if (event.type === 'step') {
      const { action, path } = event.data
      if (action === 'read') add('ok', '读取现有代码')
      else if (action === 'build') add('ok', '检查代码')
      else if (FILE_ACTIONS[action]) add('ok', FILE_ACTIONS[action], fileName(path))
    } else if (event.type === 'version') {
      const { number, status } = event.data
      if (status === 'pending') add('ok', '打包通过')
      else if (status === 'ok') add('ok', `运行正常，已生成版本 ${number}`)
      else if (status === 'unverified') add('bad', `未能验证版本 ${number} 是否正常`)
    } else if (event.type === 'message') {
      block().reply = event.data.content
    } else if (event.type === 'done') {
      if (event.data.status === 'stopped') add('bad', '已停止')
      else if (event.data.reason) add('bad', event.data.reason)
    }
  }

  if (isActive(run))
    add('run', { queued: '排队中', working: '正在写代码', building: '正在打包', verifying: '正在浏览器里试运行' }[run.status as 'queued'])
  return blocks
}
