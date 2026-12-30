const key = (projectId: string) => `appdata:${projectId}`

export function loadAppData(projectId: string): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(key(projectId)) ?? '{}')
  } catch {
    return {}
  }
}

export function saveAppData(projectId: string, data: Record<string, string>) {
  try {
    localStorage.setItem(key(projectId), JSON.stringify(data))
  } catch {
    // Storage is full or blocked. The app keeps working, only its data is not saved.
  }
}

export function copyAppData(from: string, to: string) {
  const data = localStorage.getItem(key(from))
  if (data !== null) saveAppData(to, JSON.parse(data))
}

export function clearAppData(projectId: string) {
  localStorage.removeItem(key(projectId))
}
