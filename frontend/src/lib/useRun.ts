import { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from './api'
import { activeRun, applyEvent, mergeSnapshot } from './project'
import type { Project, RunEvent } from './types'

const TYPES: RunEvent['type'][] = ['status', 'step', 'message', 'version', 'error', 'tests', 'done']
const RETRY_MS = 2000

/** Follows a run's events after `after` until it is done. Returns a function that stops following. */
export function watchRun(runId: string, after: number, onEvent: (event: RunEvent) => void): () => void {
  let source: EventSource
  let timer: ReturnType<typeof setTimeout> | undefined
  let finished = false

  const connect = () => {
    source = new EventSource(`/api/runs/${runId}/events?after=${after}`)
    for (const type of TYPES)
      source.addEventListener(type, raw => {
        // A connection problem also arrives as "error", but without data.
        if (finished || !(raw instanceof MessageEvent)) return
        after = Number(raw.lastEventId)
        onEvent({ seq: after, type, data: JSON.parse(raw.data) } as RunEvent)
        if (type === 'done') stop()
      })
    source.addEventListener('error', raw => {
      // The browser retries by itself unless it has given up, for example after a 502.
      if (finished || raw instanceof MessageEvent || source.readyState !== EventSource.CLOSED) return
      timer = setTimeout(connect, RETRY_MS)
    })
  }
  const stop = () => {
    finished = true
    clearTimeout(timer)
    source.close()
  }
  connect()
  return stop
}

export function useRun(projectId: string) {
  const [project, setProject] = useState<Project | null>(null)
  const [error, setError] = useState<ApiError | null>(null)

  const refresh = useCallback(async () => {
    try {
      const loaded = await api.project(projectId)
      setProject(shown => mergeSnapshot(shown, loaded))
      setError(null)
    } catch (e) {
      setError(e as ApiError)
    }
  }, [projectId])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const run = project ? activeRun(project) : undefined
  const runId = run?.id
  const known = run?.events.at(-1)?.seq ?? 0
  useEffect(() => {
    if (!runId) return
    return watchRun(runId, known, event => {
      setProject(p => p && applyEvent(p, runId, event))
      if (event.type === 'done') void refresh()
    })
    // `known` is only the starting point; reconnecting on every event would be wasteful.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, refresh])

  return { project, run, error, refresh }
}
