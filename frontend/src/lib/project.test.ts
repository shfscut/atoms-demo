import { expect, test } from 'vitest'
import { applyEvent, chooseVersion, mergeSnapshot, restoredSince } from './project'
import type { Project, RunEvent, Version } from './types'

const version = (number: number, status: Version['status'], source: Version['source'] = 'edit'): Version => ({
  id: `v${number}`, number, status, source, base_version_id: null, run_id: 'r1', created_at: '',
})
const project = (versions: Version[] = [], current: string | null = null): Project => ({
  id: 'p', title: '', is_example: false, current_version_id: current, versions, remaining: 1, limit: null,
  runs: [{ id: 'r1', kind: 'generate', status: 'queued', prompt: '', repair_count: 0, end_reason: null, created_at: '', events: [] }],
})
const event = (seq: number, type: RunEvent['type'], data: object) => ({ seq, type, data }) as RunEvent

test('events are applied once', () => {
  const step = event(1, 'step', { agent: 'alex', action: 'write', path: '/src/a.ts' })
  let p = applyEvent(project(), 'r1', step)
  const again = applyEvent(p, 'r1', step)
  expect(again).toBe(p)
  p = applyEvent(p, 'r1', event(2, 'status', { status: 'verifying', repair_count: 1 }))
  expect(p.runs[0].events).toHaveLength(2)
  expect([p.runs[0].status, p.runs[0].repair_count]).toEqual(['verifying', 1])
})

test('version events add and update versions', () => {
  let p = applyEvent(project(), 'r1', event(1, 'version', { id: 'v1', number: 1, source: 'generate', status: 'pending' }))
  expect(p.versions.map(v => [v.id, v.status, v.run_id])).toEqual([['v1', 'pending', 'r1']])
  expect(p.current_version_id).toBeNull()
  p = applyEvent(p, 'r1', event(2, 'version', { id: 'v1', number: 1, source: 'generate', status: 'ok' }))
  expect(p.versions).toHaveLength(1)
  expect(p.current_version_id).toBe('v1')
})

test('done ends the run', () => {
  const p = applyEvent(project(), 'r1', event(1, 'done', { status: 'failed', reason: '开发超时' }))
  expect([p.runs[0].status, p.runs[0].end_reason]).toEqual(['failed', '开发超时'])
})

test('chooses which version to show', () => {
  const ok = version(1, 'ok')
  expect(chooseVersion(project())).toBeNull()
  expect(chooseVersion(project([ok], 'v1'))?.id).toBe('v1')
  expect(chooseVersion(project([ok, version(2, 'pending')], 'v1'))?.id).toBe('v2')
  expect(chooseVersion(project([ok, version(2, 'unverified')], 'v1'))?.id).toBe('v2')
  expect(chooseVersion(project([ok, version(2, 'error')], 'v1'))?.id).toBe('v1')
  expect(chooseVersion(project([version(1, 'unverified'), version(2, 'ok')], 'v2'))?.id).toBe('v2')
})

test('stopping an edit goes back to the current version', () => {
  const p = project([version(1, 'ok'), { ...version(2, 'unverified'), run_id: 'r1' }], 'v1')
  for (const status of ['stopped', 'interrupted'] as const) {
    p.runs[0].status = status
    expect(chooseVersion(p)?.id).toBe('v1')
    expect(chooseVersion({ ...p, current_version_id: null })?.id).toBe('v2')
  }
  p.runs[0].status = 'unverified'
  expect(chooseVersion(p)?.id).toBe('v2')
})

test('a restored version is newer than the failed run before it', () => {
  const p = project([version(1, 'ok'), { ...version(2, 'ok', 'restore'), created_at: '2026-01-02T00:00:00Z' }], 'v2')
  p.runs[0].created_at = '2026-01-01T00:00:00Z'
  expect(restoredSince(p)).toBe(true)
  p.runs[0].created_at = '2026-01-03T00:00:00Z'
  expect(restoredSince(p)).toBe(false)
})

test('a snapshot that is older than the live events does not undo them', () => {
  const pending = event(1, 'version', { id: 'v1', number: 1, source: 'generate', status: 'pending' })
  const snapshot = applyEvent(project(), 'r1', pending)
  const live = applyEvent(snapshot, 'r1', event(2, 'version', { id: 'v1', number: 1, source: 'generate', status: 'ok' }))
  const merged = mergeSnapshot(live, snapshot)
  expect(merged.runs[0].events.map(e => e.seq)).toEqual([1, 2])
  expect([merged.versions[0].status, merged.current_version_id]).toEqual(['ok', 'v1'])
  expect(mergeSnapshot(snapshot, live)).toEqual(live)
  expect(mergeSnapshot(null, live)).toBe(live)
})
