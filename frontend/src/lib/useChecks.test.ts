import { afterEach, expect, test, vi } from 'vitest'
import { api } from './api'
import { testVersion } from './useChecks'

afterEach(() => vi.restoreAllMocks())

test('tells the server at once when the tests cannot run, because it would wait for half an hour', async () => {
  vi.spyOn(api, 'version').mockRejectedValue(new Error('offline'))
  const report = vi.spyOn(api, 'reportTests').mockResolvedValue()
  await testVersion('v1', new AbortController().signal)
  expect(report).toHaveBeenCalledExactlyOnceWith('v1', [])
})

test('says nothing when the page is left, so that the tests run when the visitor returns', async () => {
  const controller = new AbortController()
  vi.spyOn(api, 'version').mockImplementation(async () => {
    controller.abort()
    return { files: { '/TESTS.json': '{"checks":[{"name":"n","steps":[]}]}' }, js: '', css: '' } as any
  })
  const report = vi.spyOn(api, 'reportTests').mockResolvedValue()
  await testVersion('v1', controller.signal)
  expect(report).not.toHaveBeenCalled()
})
