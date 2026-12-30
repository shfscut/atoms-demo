import { expect, test } from 'vitest'
import { describeRun } from './steps'
import type { Run, RunEvent, RunStatus } from './types'

const run = (status: RunStatus, ...events: [string, object][]): Run => ({
  id: 'r', kind: 'generate', status, prompt: 'p', repair_count: 0, end_reason: null, created_at: '',
  events: events.map(([type, data], i) => ({ seq: i + 1, type, data }) as RunEvent),
})
const status = (value: string, repair_count = 0): [string, object] => ['status', { status: value, repair_count }]
const step = (action: string, path = ''): [string, object] => ['step', { agent: 'alex', action, path }]
const version = (value: string): [string, object] => ['version', { id: 'v', number: 1, source: 'generate', status: value }]
const lines = (r: Run) => describeRun(r).flatMap(b => b.lines.map(l => [l.state, l.text, l.code ?? '']))

test('queued run', () => {
  expect(lines(run('queued', status('queued')))).toEqual([['run', '排队中', '']])
})

test('last line is in progress while the run is active', () => {
  const r = run('working', status('queued'), status('working'), step('write', '/src/game.ts'), step('write', '/src/App.tsx'))
  expect(lines(r)).toEqual([['ok', '写入', 'game.ts'], ['ok', '写入', 'App.tsx'], ['run', '正在写代码', '']])
})

test('repeated reads, edits and checks are shown once', () => {
  const r = run('working', status('working'), step('read', '/src/a.ts'), step('read', '/src/b.ts'), step('edit', '/src/a.ts'), step('edit', '/src/a.ts'), step('build'), step('build'))
  expect(lines(r).slice(0, -1)).toEqual([['ok', '读取现有代码', ''], ['ok', '修改', 'a.ts'], ['ok', '检查代码', '']])
})

test('successful run ends with the version and the reply', () => {
  const r = run('succeeded', status('working'), step('write', '/src/App.tsx'), status('building'), version('pending'), status('verifying'), version('ok'), ['message', { role: 'alex', content: '做好了' }], ['done', { status: 'succeeded', reason: null }])
  expect(lines(r)).toEqual([['ok', '写入', 'App.tsx'], ['ok', '打包通过', ''], ['ok', '运行正常，已生成版本 1', '']])
  expect(describeRun(r)[0].reply).toBe('做好了')
})

test('verifying', () => {
  const r = run('verifying', status('working'), status('building'), version('pending'), status('verifying'))
  expect(lines(r)).toEqual([['ok', '打包通过', ''], ['run', '正在浏览器里试运行', '']])
})

test.each([
  ['failed', '开发超时', 'bad', '开发超时'],
  ['stopped', null, 'bad', '已停止'],
  ['interrupted', '服务重启，任务已中断', 'bad', '服务重启，任务已中断'],
])('%s', (value, reason, state, text) => {
  const r = run(value as RunStatus, status('working'), ['done', { status: value, reason }])
  expect(lines(r)).toEqual([[state, text, '']])
})

test('unverified', () => {
  const r = run('unverified', status('working'), status('building'), version('pending'), status('verifying'), version('unverified'), ['done', { status: 'unverified', reason: null }])
  expect(lines(r).at(-1)).toEqual(['bad', '未能验证版本 1 是否正常', ''])
})
