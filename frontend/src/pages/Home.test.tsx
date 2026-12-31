import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { Home } from './Home'

const HOME = { projects: [], examples: [], remaining: 10, limit: null }

let root: Root
let answerHome: (response: Response) => void
let fetched: ReturnType<typeof vi.fn>

const created = () => fetched.mock.calls.filter(([, options]) => options.method === 'POST')
const form = () => document.querySelector('form')!
const button = () => document.querySelector<HTMLButtonElement>('button[type=submit]')!

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  fetched = vi.fn((_url: string, options: RequestInit) =>
    options.method === 'GET'
      ? new Promise<Response>(resolve => (answerHome = resolve))
      : Promise.resolve(Response.json({ project_id: 'p1', run_id: 'r1' })),
  )
  vi.stubGlobal('fetch', fetched)
  root = createRoot(document.body.appendChild(document.createElement('div')))
  await act(async () => root.render(<Home />))
  const input = document.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '做一个待办清单')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
})

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

// The first answer sets the cookie. A project created without it belonged to another visitor and was "not found".
test('starts no project before the visitor is known', async () => {
  expect(button().disabled).toBe(true)
  await act(async () => form().requestSubmit())
  expect(created()).toHaveLength(0)
})

test('starts the project once the visitor is known', async () => {
  await act(async () => answerHome(Response.json(HOME)))
  expect(button().disabled).toBe(false)
  await act(async () => form().requestSubmit())
  expect(created()).toHaveLength(1)
  expect(location.pathname).toBe('/p/p1')
})
