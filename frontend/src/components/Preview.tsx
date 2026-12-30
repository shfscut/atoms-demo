import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'
import { loadAppData, saveAppData } from '@/lib/appData'
import { chooseVersion, isActive } from '@/lib/project'
import type { AppError, Project, Report, VersionDetail } from '@/lib/types'
import { buildSrcdoc, SANDBOX } from '@/preview/srcdoc'
import { createVerifier } from '@/preview/verifier'

type AppMessage = { source: 'atoms-app' } & (
  | { type: 'loaded'; empty: boolean }
  | ({ type: 'error' } & AppError)
  | { type: 'storage'; data: Record<string, string> }
)

// Set while an app is starting. If it is still there on the next visit, the app froze the page last time.
const startingKey = (versionId: string) => `starting:${versionId}`

interface FrameProps {
  projectId: string
  version: VersionDetail
  onReport(report: Report): void
}

/** Runs one version in a sandboxed iframe and reports what happens in it. */
function AppFrame({ projectId, version, onReport }: FrameProps) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [html] = useState(() => buildSrcdoc(version.js, version.css, loadAppData(projectId)))
  const [verified] = useState(version.status === 'ok')
  const report = useRef(onReport)
  useEffect(() => {
    report.current = onReport
  })

  useEffect(() => {
    let watching = verified
    const send = (r: Report) =>
      report.current(r.result === 'error' ? { ...r, app_data: JSON.stringify(loadAppData(projectId)) } : r)
    const verifier = verified
      ? null
      : createVerifier({
          onResult(r) {
            watching = r.result === 'ok'
            send(r)
          },
        })
    const onMessage = (event: MessageEvent<AppMessage>) => {
      if (event.source !== frame.current?.contentWindow || event.data?.source !== 'atoms-app') return
      const message = event.data
      if (message.type === 'loaded') {
        sessionStorage.removeItem(startingKey(version.id))
        verifier?.loaded(message.empty)
      } else if (message.type === 'storage') {
        saveAppData(projectId, message.data)
      } else if (message.type === 'error') {
        const { name, message: text, stack } = message
        if (watching) {
          watching = false
          send({ result: 'error', error: { kind: 'runtime', name, message: text, stack } })
        } else verifier?.error({ name, message: text, stack })
      }
    }
    const onVisibility = () => (document.hidden ? verifier?.pause() : verifier?.resume())
    window.addEventListener('message', onMessage)
    document.addEventListener('visibilitychange', onVisibility)
    onVisibility()
    return () => {
      verifier?.dispose()
      window.removeEventListener('message', onMessage)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [projectId, version.id, verified])

  return <iframe ref={frame} title="生成的应用" sandbox={SANDBOX} srcDoc={html} className="block size-full border-0" />
}

function Cover({ busy, title, children }: { busy?: boolean; title: string; children?: ReactNode }) {
  return (
    <div className="absolute inset-0 grid place-content-center justify-items-center bg-white/90 p-6 text-center">
      {busy && (
        <div className="mb-4 h-1 w-44 overflow-hidden rounded-full bg-muted">
          <div className="h-full w-2/5 animate-[sweep_1.2s_ease-in-out_infinite] bg-run" />
        </div>
      )}
      <h3 className="mb-1 text-lg font-bold">{title}</h3>
      <div className="max-w-md text-muted-foreground">{children}</div>
    </div>
  )
}

export function Preview({ project, refresh }: { project: Project; refresh(): Promise<void> }) {
  const version = chooseVersion(project)
  const run = project.runs.find(isActive)
  const lastRun = project.runs.at(-1)
  const id = version?.id
  const [detail, setDetail] = useState<VersionDetail | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [allowed, setAllowed] = useState<string | null>(null) // The version the visitor or a live run started.
  const [checking, setChecking] = useState(false)

  useEffect(() => {
    if (!id) return
    let stale = false
    api.version(id).then(
      v => {
        if (stale) return
        setError('')
        setDetail(v)
      },
      (e: ApiError) => !stale && setError(e.message),
    )
    return () => {
      stale = true
    }
  }, [id, attempt])

  const onReport = useCallback(
    async (report: Report) => {
      if (!id) return
      try {
        await api.report(id, report)
      } catch {
        // The server gives up waiting by itself, and the version can be verified again.
      }
      setChecking(false)
      await refresh()
    },
    [id, refresh],
  )

  const frozeBefore = id !== undefined && allowed !== id && sessionStorage.getItem(startingKey(id)) !== null
  const mayRun = version && (allowed === id || (version.status !== 'unverified' && !frozeBefore))
  const ready = detail && detail.id === id
  useEffect(() => {
    if (!mayRun || !ready || !id) return
    setAllowed(id)
    sessionStorage.setItem(startingKey(id), '1')
  }, [mayRun, ready, id])

  const start = () => {
    if (!id) return
    sessionStorage.removeItem(startingKey(id))
    setAllowed(id)
    setChecking(version?.status === 'unverified')
    setAttempt(n => n + 1)
  }

  let cover: ReactNode = null
  if (!version) {
    if (run) cover = <Cover busy title={run.status === 'queued' ? '正在排队' : 'Alex 正在写代码'}>一般需要 1 到 4 分钟，写好后会自动在这里运行。</Cover>
    else if (lastRun) cover = <Cover title="这次没有生成成功">{lastRun.end_reason ?? '可以回到首页重新开始。'}</Cover>
  } else if (error) {
    cover = <Cover title="应用没有加载出来"><p className="mb-3">{error}</p><Button variant="outline" onClick={start}>重新加载</Button></Cover>
  } else if (!mayRun) {
    cover = <Cover title="这个版本还没有验证过"><p className="mb-3">上次没有等到它正常运行。它可能会让页面变慢。</p><Button onClick={start}>运行这个版本</Button></Cover>
  } else if (version.status === 'pending' || checking) {
    cover = <Cover busy title="正在验证">应用已经打开，正在确认它不会崩溃。</Cover>
  } else if (!ready) {
    cover = <Cover busy title="正在加载应用" />
  }

  return (
    <div className="relative mx-4 mb-4 flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border bg-white">
      {version?.status === 'unverified' && mayRun && !checking && (
        <div className="flex items-center gap-3 border-b bg-run-soft px-4 py-2">
          <span className="flex-1">未能验证这个版本是否正常。</span>
          <Button variant="outline" size="sm" onClick={start}>重新验证</Button>
        </div>
      )}
      <div className="relative min-h-0 flex-1">
        {mayRun && ready && <AppFrame key={`${id}-${attempt}`} projectId={project.id} version={detail} onReport={onReport} />}
        {cover}
      </div>
    </div>
  )
}
