import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Project, Version } from '@/lib/types'
import { Workspace } from './Workspace'

const USED_UP = '今天的次数已用完，明天 0 点恢复'
const VERSION: Version = {
  id: 'v1', number: 1, source: 'generate', status: 'ok', base_version_id: null, run_id: null, created_at: '2026-12-31T00:00:00Z',
}
const EXAMPLE: Project = {
  id: 'example', title: '贪吃蛇', is_example: true, current_version_id: 'v1', versions: [VERSION], runs: [], remaining: 10, limit: null,
}

let root: Root

async function open(project: Project) {
  vi.stubGlobal('fetch', vi.fn((url: string) =>
    Promise.resolve(Response.json(url.includes('/versions/') ? { ...VERSION, files: {}, js: '', css: '', error: null } : project)),
  ))
  await act(async () => root.render(<Workspace projectId={project.id} />))
}

const hint = () => document.querySelector('form span')!.textContent
const breakIt = () => [...document.querySelectorAll('button')].find(b => b.textContent!.includes('弄坏它'))!
const tooltip = () => breakIt().closest('span[title]')?.getAttribute('title')

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  // jsdom does not scroll.
  Element.prototype.scrollTo = () => {}
  Element.prototype.scrollIntoView = () => {}
  root = createRoot(document.body.appendChild(document.createElement('div')))
})

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

test('says that changing an example makes a copy', async () => {
  await open(EXAMPLE)
  expect(hint()).toBe('修改时会先复制一份到你的项目')
  expect(breakIt().disabled).toBe(false)
  expect(tooltip()).toBe('故意改坏代码，看它怎么发现并修好')
})

// The buttons were grey on an example without a reason, which looked like a broken site.
test('says why an example cannot be changed when no runs are left', async () => {
  await open({ ...EXAMPLE, remaining: 0, limit: USED_UP })
  expect(hint()).toBe(`${USED_UP}。已有应用仍可使用。`)
  expect(breakIt().disabled).toBe(true)
  expect(tooltip()).toBe(USED_UP)
})

test('says that a request for an example is too long', async () => {
  await open(EXAMPLE)
  const input = document.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '改'.repeat(2001))
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(hint()).toBe('要求太长了，最多 2000 字')
})
