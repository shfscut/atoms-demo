import { expect, test } from 'vitest'
import { checkingFunctions, describeRun, draftSpec, failedTests, lastError, openCrash, testing } from './steps'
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
  expect(lines(r).at(-1)).toEqual(['bad', '版本 1 还没验证完，打开预览时会自动继续', ''])
})

test('unverified, but verified when the visitor came back', () => {
  const r = run('unverified', status('working'), version('pending'), version('unverified'), ['done', { status: 'unverified', reason: null }])
  const now = { id: 'v', number: 1, source: 'generate', status: 'ok', run_id: 'r', base_version_id: null, created_at: '' } as const
  expect(describeRun(r, [now]).at(-1)!.lines.at(-1)).toEqual({ state: 'ok', text: '运行正常，已生成版本 1' })
})

const crash: [string, object] = ['error', { kind: 'runtime', name: 'TypeError', message: 'x is undefined' }]

test('a crash during verification and its repair', () => {
  const r = run('working', status('working'), step('write', '/src/App.tsx'), status('building'), version('pending'), status('verifying'), version('error'), crash, status('working', 1), step('edit', '/src/App.tsx'))
  const blocks = describeRun({ ...r, repair_count: 1 })
  expect(blocks.map(b => [b.who, b.note])).toEqual([['Alex', '工程师'], ['浏览器', '自动检测'], ['Alex', '工程师 · 第 1 次修复，最多 3 次']])
  expect(blocks[1].lines).toEqual([{ state: 'bad', text: '应用崩溃了', detail: 'TypeError: x is undefined' }])
  expect(blocks[2].lines).toEqual([{ state: 'ok', text: '修改', code: 'App.tsx' }, { state: 'run', text: '正在修复' }])
})

test('build errors belong to the engineer', () => {
  const r = run('working', status('working'), status('building'), ['error', { kind: 'build', name: '打包失败', message: 'App.tsx:3 bad' }], status('working', 1))
  expect(describeRun(r)[0]).toMatchObject({ who: 'Alex', lines: [{ state: 'bad', text: '打包没有通过', detail: 'App.tsx:3 bad' }] })
})

test('after the last failure the reason comes from the engineer', () => {
  const r = run('failed', status('working', 3), version('error'), crash, ['done', { status: 'failed', reason: '修了 3 次仍有问题' }])
  expect(describeRun(r).at(-1)).toMatchObject({ who: 'Alex', lines: [{ state: 'bad', text: '修了 3 次仍有问题' }] })
})

test('error of a run', () => {
  expect(lastError(run('working', crash))).toBe('TypeError: x is undefined')
  expect(lastError(run('working', status('working')))).toBeNull()
})

test('breaking the app is shown as done on purpose, not by the engineer', () => {
  const broken = (value: string): [string, object] => ['version', { id: 'v', number: 2, source: 'break', status: value }]
  const r = { ...run('verifying', status('queued'), status('building'), broken('pending'), status('verifying'), broken('ok'), status('building')), kind: 'break' as const }
  expect(describeRun(r)).toEqual([{
    who: '演示', note: '人为破坏', lines: [
      { state: 'ok', text: '故意改坏代码，生成版本 2' },
      { state: 'ok', text: '版本 2 没有崩溃，换一种方式' },
      { state: 'run', text: '正在浏览器里试运行' },
    ],
  }])
  const crashed = { ...run('working', broken('pending'), broken('error'), crash, status('working', 1)), kind: 'break' as const }
  expect(describeRun(crashed).map(b => b.who)).toEqual(['演示', '浏览器', 'Alex'])
})

const emma = (action: string, content?: string): [string, object] => ['step', { agent: 'emma', action, path: '/SPEC.md', content }]

test('Emma writes the spec before Alex starts', () => {
  const writing = run('working', status('queued'), status('working'), emma('start'))
  expect(describeRun(writing)).toEqual([{ who: 'Emma', note: '产品经理', lines: [{ state: 'run', text: '正在写需求文档' }] }])
  expect(draftSpec(writing)).toBeNull()

  const written = run('working', status('working'), emma('start'), emma('spec', '# 规格'))
  expect(describeRun(written)).toEqual([
    { who: 'Emma', note: '产品经理', lines: [{ state: 'ok', text: '写好需求文档', code: 'SPEC.md' }] },
    { who: 'Alex', note: '工程师', lines: [{ state: 'run', text: '正在写代码' }] },
  ])
  expect(draftSpec(written)).toBe('# 规格')
})

test.each([['unchanged', 'ok', '需求文档无需更新'], ['failed', 'bad', '需求文档暂时没写成，直接开始开发']])('Emma: %s', (action, state, text) => {
  const r = run('working', status('working'), emma('start'), emma(action), step('write', '/src/App.tsx'))
  expect(describeRun(r)[0].lines).toEqual([{ state, text }])
  expect(describeRun(r)[1].who).toBe('Alex')
})

const tina = (action: string): [string, object] => ['step', { agent: 'tina', action, path: '/TESTS.json' }]
const started: [string, object] = ['tests', { state: 'start', version_id: 'v', count: 2 }]
const finished = (ok: boolean, manual: string[] = []): [string, object] => ['tests', {
  state: 'done', version_id: 'v', count: 2, manual, results: [{ name: '能添加', ok: true, detail: '' }, { name: '能删除', ok, detail: ok ? '' : '没有看到\n当时页面上的文字：…' }],
}]

test('Tina writes the tests and the browser runs them', () => {
  const writing = run('verifying', status('working'), version('pending'), status('verifying'), version('ok'), tina('start'))
  expect(describeRun(writing).at(-1)).toEqual({ who: 'Tina', note: '测试工程师', lines: [{ state: 'run', text: '正在写功能测试，你可以先用起来' }] })

  const running = run('verifying', status('working'), version('pending'), status('verifying'), version('ok'), tina('start'), tina('tests'), started)
  expect(testing(running)?.version_id).toBe('v')
  expect(describeRun(running).at(-1)!.lines).toEqual([{ state: 'ok', text: '写好功能测试' }, { state: 'run', text: '正在测试 2 项功能' }])
  expect([writing, running].map(checkingFunctions)).toEqual([true, true])
  expect(checkingFunctions(run('verifying', version('pending')))).toBe(false)

  const done = run('succeeded', version('ok'), started, finished(true, ['颜色']), ['message', { role: 'alex', content: '做好了' }], ['done', { status: 'succeeded', reason: null }])
  expect([testing(done), failedTests(done)]).toEqual([null, false])
  expect(describeRun(done).map(b => b.who)).toEqual(['Alex', 'Tina', 'Alex'])
  expect(describeRun(done)[1].lines.map(l => l.text)).toEqual(['能添加', '能删除', '需要你自己看一下：颜色'])
  expect(describeRun(done)[2].reply).toBe('做好了')
})

test('a failed test is not a crash, so the app stays open during the repair', () => {
  const failed: [string, object] = ['error', { kind: 'test', name: '功能测试没有通过', message: '- 能删除' }]
  const r = run('working', status('working'), crash, version('ok'), started, finished(false), failed, status('working', 1))
  expect(openCrash(r)).toBeNull()
  expect(failedTests(r)).toBe(true)
  expect(describeRun(r).filter(b => b.who === 'Tina')[0].lines[1]).toEqual({ state: 'bad', text: '能删除', detail: '没有看到' })
  expect(lastError(run('working', failed))).toBeNull()
  expect(openCrash(run('working', version('ok'), crash))).toBe('TypeError: x is undefined')
})
