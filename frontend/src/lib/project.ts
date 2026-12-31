import type { Project, Run, RunEvent, Version } from './types'

export const isActive = (run: Run) => ['queued', 'working', 'building', 'verifying'].includes(run.status)
export const activeRun = (project: Project) => project.runs.find(isActive)

/** Applies one live event. Events that were already applied are ignored, so replays are harmless. */
export function applyEvent(project: Project, runId: string, event: RunEvent): Project {
  const run = project.runs.find(r => r.id === runId)
  if (!run || run.events.some(e => e.seq >= event.seq)) return project

  const next: Run = { ...run, events: [...run.events, event] }
  let { versions, current_version_id } = project
  if (event.type === 'status') {
    next.status = event.data.status
    next.repair_count = event.data.repair_count
  } else if (event.type === 'done') {
    next.status = event.data.status
    next.end_reason = event.data.reason
  } else if (event.type === 'version') {
    const known = versions.find(v => v.id === event.data.id)
    const version: Version = {
      base_version_id: null, run_id: runId, created_at: new Date().toISOString(), ...known, ...event.data,
    }
    versions = known ? versions.map(v => (v === known ? version : v)) : [...versions, version]
    if (version.status === 'ok') current_version_id = version.id
  }
  return { ...project, versions, current_version_id, runs: project.runs.map(r => (r === run ? next : r)) }
}

/** Takes over a project loaded from the server, keeping live events that arrived while it was on its way. */
export function mergeSnapshot(shown: Project | null, loaded: Project): Project {
  let merged = loaded
  for (const run of shown?.id === loaded.id ? shown.runs : [])
    for (const event of run.events) merged = applyEvent(merged, run.id, event)
  return merged
}

/** The version the preview should show. */
export function chooseVersion({ versions, runs, current_version_id }: Project): Version | null {
  const pending = versions.find(v => v.status === 'pending')
  if (pending) return pending
  const current = versions.find(v => v.id === current_version_id)
  const latest = versions.at(-1)
  if (latest?.status !== 'unverified') return current ?? null
  if (!current) return latest
  const abandoned = ['stopped', 'interrupted'].includes(runs.find(r => r.id === latest.run_id)?.status ?? '')
  return latest.number > current.number && !abandoned ? latest : current
}

/** Whether a version was restored after the last run, whose outcome then no longer matters. */
export function restoredSince({ versions, runs }: Project): boolean {
  const last = versions.at(-1)
  return last?.source === 'restore' && Date.parse(last.created_at) > Date.parse(runs.at(-1)?.created_at ?? '')
}

export const canRestore = (version: Version) => version.status === 'ok' && version.source !== 'break'
