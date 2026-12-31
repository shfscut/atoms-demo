import { useEffect } from 'react'
import { readChecklist, runChecks } from '@/preview/checks'
import { api } from './api'
import { testing } from './steps'
import type { Run } from './types'

/** Runs the functional tests of a version when the active run asks for them. The visitor can use the app meanwhile. */
export function useChecks(run: Run | undefined) {
  const versionId = run ? testing(run)?.version_id : undefined
  useEffect(() => {
    if (!versionId) return
    const controller = new AbortController()
    void (async () => {
      const { files, js, css } = await api.version(versionId)
      const results = await runChecks(readChecklist(files), js, css, controller.signal)
      await api.reportTests(versionId, results)
    })().catch(() => {}) // Without a report the server delivers the app and says that it was not tested.
    return () => controller.abort()
  }, [versionId])
}
