import type { CheckResult, Home, Project, Report, VersionDetail } from './types'

export class ApiError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('network', '网络连接失败，请稍后再试')
  }
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null)
    throw new ApiError(data?.error?.code ?? 'server', data?.error?.message ?? '服务暂时不可用，请稍后再试')
  return data as T
}

export const api = {
  home: () => request<Home>('GET', '/projects'),
  createProject: (prompt: string) => request<{ project_id: string; run_id: string }>('POST', '/projects', { prompt }),
  project: (id: string) => request<Project>('GET', `/projects/${id}`),
  copy: (projectId: string) => request<{ project_id: string }>('POST', `/projects/${projectId}/copy`),
  sendMessage: (projectId: string, content: string) =>
    request<{ project_id: string; run_id: string }>('POST', `/projects/${projectId}/messages`, { content }),
  retry: (projectId: string) =>
    request<{ project_id: string; run_id: string }>('POST', `/projects/${projectId}/retry`),
  break: (projectId: string) =>
    request<{ project_id: string; run_id: string }>('POST', `/projects/${projectId}/break`),
  version: (id: string) => request<VersionDetail>('GET', `/versions/${id}`),
  restore: (versionId: string) => request<{ version_id: string }>('POST', `/versions/${versionId}/restore`),
  report: (versionId: string, report: Report) => request<void>('POST', `/versions/${versionId}/reports`, report),
  reportTests: (versionId: string, results: CheckResult[]) =>
    request<void>('POST', `/versions/${versionId}/tests`, { results }),
  stop: (runId: string) => request<void>('POST', `/runs/${runId}/stop`),
}
