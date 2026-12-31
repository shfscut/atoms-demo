import { JSDOM } from 'jsdom'
import { expect, test } from 'vitest'
import type { Step } from '@/lib/types'
import { readChecklist, splitAtReloads } from './checks'
import { buildSrcdoc } from './srcdoc'

/** Runs an app written in plain JS together with the steps, and returns what the tester reports. */
async function run(app: string, steps: Step[], data: Record<string, string> = {}): Promise<{ detail: string; data: Record<string, string> }> {
  const html = buildSrcdoc(`const root = document.getElementById('root'); ${app}`, '', data, steps)
  return new Promise(resolve => {
    const dom = new JSDOM(html, {
      runScripts: 'dangerously',
      pretendToBeVisual: true,
      beforeParse(window) {
        window.postMessage = ((message: any) => {
          if (message.type === 'tested') resolve(JSON.parse(JSON.stringify(message)))
        }) as any
      },
    })
    void dom
  })
}
const click = (target: string, near?: string): Step => ({ action: 'click', target, near })
const see = (target: string): Step => ({ action: 'see', target })
const fill = (target: string, value: string): Step => ({ action: 'fill', target, value })

const TODO = `
  root.innerHTML = '<form><input placeholder="要做什么"><button>添加</button></form><ul></ul>'
  const ul = root.querySelector('ul')
  const draw = items => {
    localStorage.items = JSON.stringify(items)
    ul.innerHTML = items.map(i => '<li><span>' + i + '</span><button>删除</button></li>').join('')
    ;[...ul.querySelectorAll('button')].forEach((b, n) => (b.onclick = () => draw(items.filter((_, k) => k !== n))))
  }
  draw(JSON.parse(localStorage.items ?? '[]'))
  root.querySelector('form').onsubmit = e => {
    e.preventDefault()
    draw([...JSON.parse(localStorage.items), root.querySelector('input').value])
  }`

test.concurrent('fills, clicks and tells equal buttons apart by the text next to them', async () => {
  const result = await run(TODO, [
    fill('要做什么', '买菜'), click('添加'), fill('要做什么', '跑步'), { action: 'press', value: 'Enter' },
    see('跑步'), click('删除', '买菜'), { action: 'not_see', target: '买菜' }, see('跑步'),
  ])
  expect(result).toMatchObject({ detail: '', data: { items: '["跑步"]' } })
})

test.concurrent('starts with the data of the page before a reload', async () => {
  expect((await run(TODO, [see('买菜')], { items: '["买菜"]' })).detail).toBe('')
})

test.concurrent('says which step failed and what was on the page', async () => {
  const { detail } = await run(`root.innerHTML = '<p>剩余 3 项</p>'`, [click('提交')])
  expect(detail).toContain('点击“提交”，找不到这个元素\n')
  expect(detail).toContain('剩余3项')
}, 10_000)

test.concurrent('a wrong result fails', async () => {
  const { detail } = await run(`root.innerHTML = '<p>合计 5 元</p>'`, [see('合计 6 元')])
  expect(detail).toContain('应当看到“合计 6 元”，但没有看到\n')
}, 10_000)

test.concurrent('text is compared without spaces and thousands separators, and only if it is visible', async () => {
  const app = `root.innerHTML = '<p>利息 <b>541,500.00</b> 元</p><p style="display:none">秘密</p><select><option>高</option><option selected>低</option></select>'`
  const steps: Step[] = [see('利息541500.00元'), see('低'), { action: 'not_see', target: '秘密' }, { action: 'not_see', target: '高' }]
  expect((await run(app, steps)).detail).toBe('')
})

test.concurrent('finds a field by the caption beside it and chooses options by their text', async () => {
  const app = `root.innerHTML = '<div><div><span>年利率</span><input id="a"></div><div><span>期限</span><select id="b"><option value="1">一年</option><option value="2">两年</option></select></div><p></p></div>'
    root.addEventListener('change', () => (root.querySelector('p').textContent = 'r' + root.querySelector('#a').value + 't' + root.querySelector('#b').value))`
  expect((await run(app, [fill('年利率', '3.6'), fill('期限', '两年'), see('r3.6t2')])).detail).toBe('')
})

test.concurrent('keys reach listeners on the window', async () => {
  const app = `root.innerHTML = '<p>-</p>'; addEventListener('keydown', e => (root.textContent = e.key + '/' + e.code + '/' + e.keyCode))`
  expect((await run(app, [{ action: 'press', value: 'ArrowUp' }, see('ArrowUp/ArrowUp/38')])).detail).toBe('')
  expect((await run(app, [{ action: 'press', value: 'Space' }, see('/Space/32')])).detail).toBe('')
})

test.concurrent('a disabled button cannot be clicked', async () => {
  expect((await run(`root.innerHTML = '<button disabled>开始</button>'`, [click('开始')])).detail).toContain('禁用')
})

test.concurrent('focus stays inside the test', async () => {
  const app = `root.innerHTML = '<input placeholder="名字"><p></p>'
    root.querySelector('input').addEventListener('blur', () => (root.querySelector('p').textContent = '已离开'))`
  expect((await run(app, [fill('名字', 'a'), click('名字'), { action: 'press', value: 'a' }, { action: 'not_see', target: '已离开' }])).detail).toBe('')
})

test.concurrent('without steps the page has no tester', () => {
  expect(buildSrcdoc('', '', {})).not.toContain('__TEST_STEPS__')
})

test.concurrent('reloads split the steps into pages', () => {
  const reload: Step = { action: 'reload' }
  expect(splitAtReloads([see('a'), reload, see('b'), reload])).toEqual([[see('a')], [see('b')], []])
})

test.concurrent('reads the tests saved with a version', () => {
  expect(readChecklist({ '/TESTS.json': '{"checks":[{"name":"n","steps":[]}]}' })).toHaveLength(1)
  for (const files of [{}, { '/TESTS.json': '{}' }, { '/TESTS.json': 'x' }]) expect(readChecklist(files as any)).toEqual([])
})

test.concurrent('clicks the tab itself, not the tab list around it that contains the same text', async () => {
  const app = `root.innerHTML = '<div><button>等额本金</button></div><section><h2>还款计划</h2><div role="tablist" aria-label="方案"><button role="tab">等额本息</button><button role="tab">等额本金</button></div><p></p></section>'
    root.querySelectorAll('button').forEach((b, i) => (b.onclick = () => (root.querySelector('p').textContent = '点了第' + i + '个')))`
  expect((await run(app, [click('等额本金', '还款计划'), see('点了第2个')])).detail).toBe('')
})

test.concurrent('an app that shows nothing but text is not empty', async () => {
  expect((await run(`root.textContent = '你好'`, [see('你好')])).detail).toBe('')
})
