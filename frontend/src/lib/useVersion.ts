import { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from './api'
import type { VersionDetail } from './types'

/** Loads one version with its files. While another one loads, `detail` is null. */
export function useVersion(id: string | undefined) {
  const [detail, setDetail] = useState<VersionDetail | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!id) return
    let stale = false
    api.version(id).then(
      version => {
        if (stale) return
        setError('')
        setDetail(version)
      },
      (e: ApiError) => !stale && setError(e.message),
    )
    return () => {
      stale = true
    }
  }, [id, attempt])

  const reload = useCallback(() => setAttempt(n => n + 1), [])
  return { detail: detail?.id === id ? detail : null, error, attempt, reload }
}
