import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { loadAppData, saveAppData } from '@/lib/appData'
import { canRestore, chooseVersion, isActive } from '@/lib/project'
import { describeRun, lastError, MAX_REPAIRS } from '@/lib/steps'
import type { AppError, Project, Report, Version, VersionDetail } from '@/lib/types'
import type { useVersion } from '@/lib/useVersion'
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
        localStorage.removeItem(startingKey(version.id))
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

interface PreviewProps {
  project: Project
  viewed: Version | null // An earlier version the visitor wants to see instead of the current one.
  loaded: ReturnType<typeof useVersion>
  onReport(versionId: string, report: Report): Promise<void>
}

export function Preview({ project, viewed, loaded, onReport }: PreviewProps) {
  const version = viewed ?? chooseVersion(project)
  const run = project.runs.find(isActive)
  const lastRun = project.runs.at(-1)
  // A crashed app is taken down until the next version arrives. If none does, the old one starts afresh.
  const crash = run && !viewed && version?.status !== 'pending' ? lastError(run) : null
  const repairing = crash !== null
  const id = version?.id
  const { detail, error, attempt, reload } = loaded
  const [allowed, setAllowed] = useState<string | null>(null) // The version the visitor or a live run started.
  const [reported, setReported] = useState<string | null>(null) // The version whose result has been sent.
  const [crashed, setCrashed] = useState<string | null>(null) // An earlier version that failed while being viewed.

  async function report(result: Report) {
    if (!id) return
    if (viewed) {
      if (result.result === 'error') setCrashed(id)
      return
    }
    // If this fails, the server gives up waiting by itself, and the version can be verified again.
    await onReport(id, result)
    setReported(id)
  }

  const frozeBefore = id !== undefined && allowed !== id && localStorage.getItem(startingKey(id)) !== null
  const mayRun = version && (!viewed || canRestore(viewed)) && (allowed === id || !frozeBefore)
  const checking = !viewed && version?.status === 'unverified' && reported !== id
  useEffect(() => {
    if (!mayRun || !detail || !id) return
    setAllowed(id)
    localStorage.setItem(startingKey(id), '1')
  }, [mayRun, detail, id])

  const start = () => {
    if (!id) return
    localStorage.removeItem(startingKey(id))
    setAllowed(id)
    setReported(null)
    setCrashed(null)
    reload()
  }

  let cover: ReactNode = null
  if (run && repairing) {
    cover = (
      <Cover busy title={run.repair_count ? 'Alex 正在修复' : '应用崩溃了'}>
        {run.repair_count
          ? `第 ${run.repair_count} 次尝试，最多 ${MAX_REPAIRS} 次。`
          : '已经抓到浏览器里的真实报错，正在交给 Alex。'}
        <pre className="mt-3 max-h-40 overflow-auto rounded-lg bg-bad-soft p-3 text-left font-mono text-[12.5px] whitespace-pre-wrap text-bad">{crash}</pre>
      </Cover>
    )
  } else if (!version) {
    const now = run && describeRun(run).at(-1)
    if (run && now) cover = <Cover busy title={run.status === 'queued' ? '正在排队' : `${now.who} ${now.lines.at(-1)?.text}`}>一般需要 1 到 4 分钟，写好后会自动在这里运行。</Cover>
    else if (lastRun) cover = <Cover title="这次没有生成成功">{lastRun.end_reason ?? '可以在对话里重新提出要求。'}</Cover>
  } else if (error) {
    cover = <Cover title="应用没有加载出来"><p className="mb-3">{error}</p><Button variant="outline" onClick={start}>重新加载</Button></Cover>
  } else if (viewed && !canRestore(viewed)) {
    cover = <Cover title={viewed.status === 'unverified' ? '这个版本没有验证过' : '这个版本会崩溃'}>所以这里不运行它。可以查看它的文档和代码。</Cover>
  } else if (viewed && crashed === id) {
    cover = <Cover title="这个版本现在打不开"><p className="mb-3">它可能读不了较新版本保存的应用数据。</p><Button variant="outline" onClick={start}>再试一次</Button></Cover>
  } else if (!mayRun) {
    cover = <Cover title="这个版本上次没有打开成功"><p className="mb-3">它可能会让页面变慢或卡住。</p><Button onClick={start}>运行这个版本</Button></Cover>
  } else if (version.status === 'pending' || checking) {
    cover = <Cover busy title="正在验证">应用已经打开，正在确认它不会崩溃。</Cover>
  } else if (!detail) {
    cover = <Cover busy title="正在加载应用" />
  }

  return (
    <div className="flex h-full flex-col">
      {!viewed && version?.status === 'unverified' && mayRun && !checking && (
        <div className="flex items-center gap-3 border-b bg-run-soft px-4 py-2">
          <span className="flex-1">未能验证这个版本是否正常。</span>
          <Button variant="outline" size="sm" onClick={start}>重新验证</Button>
        </div>
      )}
      <div className="relative min-h-0 flex-1">
        {mayRun && detail && !repairing && <AppFrame key={`${id}-${attempt}`} projectId={project.id} version={detail} onReport={report} />}
        {cover}
      </div>
    </div>
  )
}
