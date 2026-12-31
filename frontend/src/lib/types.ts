export const MAX_PROMPT = 2000

export type RunStatus =
  | 'queued' | 'working' | 'building' | 'verifying'
  | 'succeeded' | 'failed' | 'unverified' | 'stopped' | 'interrupted'
export type RunKind = 'generate' | 'edit' | 'break' | 'repair' | 'retry' | 'example'
export type VersionStatus = 'pending' | 'ok' | 'error' | 'unverified'
export type VersionSource = 'generate' | 'edit' | 'repair' | 'break' | 'restore'

export interface AppError { name: string; message: string; stack: string }
export interface ErrorInfo extends AppError { kind: 'build' | 'runtime' | 'blank' | 'test' }
export interface Report { result: 'ok' | 'error' | 'no_signal'; error?: ErrorInfo; app_data?: string }

/** What a generated app sends out of its iframe. */
export type AppMessage = { source: 'atoms-app' } & (
  | { type: 'loaded'; empty: boolean }
  | ({ type: 'error' } & AppError)
  | { type: 'storage'; data: Record<string, string> }
  | { type: 'tested'; detail: string; data: Record<string, string> }
)

export interface Step {
  action: 'click' | 'fill' | 'press' | 'wait' | 'see' | 'not_see' | 'reload'
  target?: string
  value?: string
  near?: string
}
export interface Check { name: string; steps: Step[] }
export interface Checklist { checks?: Check[]; manual?: string[] }
export interface CheckResult { ok: boolean; detail: string }
export type TestsEvent =
  | { state: 'start'; version_id: string; count: number }
  | { state: 'done'; version_id: string; count: number; results: (CheckResult & { name: string })[]; manual: string[] }

export type RunEvent = { seq: number } & (
  | { type: 'status'; data: { status: RunStatus; repair_count: number } }
  | { type: 'step'; data: { agent: 'alex' | 'emma' | 'tina'; action: string; path: string; content?: string } }
  | { type: 'message'; data: { role: string; content: string } }
  | { type: 'version'; data: { id: string; number: number; source: VersionSource; status: VersionStatus } }
  | { type: 'error'; data: { kind: ErrorInfo['kind']; name: string; message: string } }
  | { type: 'tests'; data: TestsEvent }
  | { type: 'done'; data: { status: RunStatus; reason: string | null } }
)

export interface Run {
  id: string
  kind: RunKind
  status: RunStatus
  prompt: string
  repair_count: number
  end_reason: string | null
  created_at: string
  events: RunEvent[]
}

export interface Version {
  id: string
  number: number
  source: VersionSource
  status: VersionStatus
  base_version_id: string | null
  run_id: string | null
  created_at: string
}
export interface VersionDetail extends Version {
  files: Record<string, string>
  js: string
  css: string
  error: ErrorInfo | null
}

export interface Project {
  id: string
  title: string
  is_example: boolean
  current_version_id: string | null
  versions: Version[]
  runs: Run[]
  remaining: number
  limit: string | null // Why nothing more can be started today.
}
export interface ProjectSummary { id: string; title: string; created_at: string }
export interface Home { projects: ProjectSummary[]; examples: ProjectSummary[]; remaining: number; limit: string | null }
