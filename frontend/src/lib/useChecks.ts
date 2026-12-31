import { useEffect } from 'react'
import { readChecklist, runChecks } from '@/preview/checks'
import { api } from './api'
import { testing } from './steps'
import type { Run } from './types'

export async function testVersion(versionId: string, signal: AbortSignal): Promise<void> {
  try {
    const { files, js, css } = await api.version(versionId)
    await api.reportTests(versionId, await runChecks(readChecklist(files), js, css, signal))
  } catch {
    // Without results the server delivers the app and says that it was not tested. If the visitor has only left the page,
    // the server keeps waiting, and the tests run when they return.
    if (!signal.aborted) await api.reportTests(versionId, []).catch(() => {})
  }
}

/** Runs the functional tests of a version when the active run asks for them. The visitor can use the app meanwhile. */
export function useChecks(run: Run | undefined) {
  const versionId = run ? testing(run)?.version_id : undefined
  useEffect(() => {
    if (!versionId) return
    const controller = new AbortController()
    void testVersion(versionId, controller.signal)
    return () => controller.abort()
  }, [versionId])
}
