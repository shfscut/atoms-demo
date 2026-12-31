import { useState } from 'react'
import { Chat } from '@/components/Chat'
import { CodeView } from '@/components/CodeView'
import { Composer } from '@/components/Composer'
import { DocView } from '@/components/DocView'
import { Preview } from '@/components/Preview'
import { ClearData } from '@/components/ClearData'
import { Button } from '@/components/ui/button'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { VersionRail } from '@/components/VersionRail'
import { api, ApiError } from '@/lib/api'
import { clearAppData, copyAppData } from '@/lib/appData'
import { canRestore, chooseVersion, restoredSince } from '@/lib/project'
import { navigate } from '@/lib/route'
import { checkingFunctions, draftSpec, failedTests, lastError, MAX_REPAIRS } from '@/lib/steps'
import { useChecks } from '@/lib/useChecks'
import { useRun } from '@/lib/useRun'
import { useVersion } from '@/lib/useVersion'
import type { Project, Run } from '@/lib/types'
import { cn } from '@/lib/utils'

const TONE = { ok: 'bg-ok-soft text-ok', bad: 'bg-bad-soft text-bad', run: 'bg-run-soft text-run' }

function badge(project: Project, run?: Run): [keyof typeof TONE, string] | null {
  if (run && run.repair_count > 0 && run.status !== 'verifying') return ['run', `正在修复 ${run.repair_count}/${MAX_REPAIRS}`]
  if (run && checkingFunctions(run)) return ['run', '正在测试功能']
  if (run) return ['run', { queued: '排队中', working: '正在开发', building: '正在打包', verifying: '正在验证' }[run.status as 'queued']]
  if (restoredSince(project)) return ['ok', '运行正常']
  const last = project.runs.at(-1)
  if (last?.status === 'failed' && lastError(last)) return ['bad', '修复未成功']
  const version = chooseVersion(project)
  if (last?.status === 'succeeded' && failedTests(last)) return ['run', '部分功能未通过测试']
  if (last?.status === 'succeeded' && lastError(last)) return ['ok', '已自动修复']
  if (version?.status === 'ok') return ['ok', '运行正常']
  if (version?.status === 'unverified') return ['run', '未能验证']
  return project.runs.length ? ['bad', '没有可用版本'] : null
}

export function Workspace({ projectId }: { projectId: string }) {
  const { project, run, error, refresh } = useRun(projectId)
  useChecks(run)
  const latest = project ? chooseVersion(project) : null
  const [viewedId, setViewedId] = useState<string | null>(null)
  // A new version has to run to be verified, so it takes over from the one being viewed.
  if (viewedId && latest && (latest.status === 'pending' || latest.id === viewedId)) setViewedId(null)
  const viewed = project?.versions.find(v => v.id === viewedId) ?? null
  const shown = viewed ?? latest
  const loaded = useVersion(shown?.id)
  const [tab, setTab] = useState<'app' | 'doc' | 'code'>('app')
  const [breaking, setBreaking] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const [notice, setNotice] = useState('')
  const [side, setSide] = useState<'chat' | 'app'>('chat') // Small screens show one side at a time.

  /** Runs a change on the project. An example is copied first, and the visitor continues in the copy. */
  async function change(action: (id: string) => Promise<unknown>) {
    if (!project?.is_example) return action(projectId)
    const { project_id: copyId } = await api.copy(projectId)
    copyAppData(projectId, copyId)
    await action(copyId)
    navigate(`/p/${copyId}`)
  }

  async function act(request: Promise<unknown>) {
    setNotice('')
    await request.catch((e: ApiError) => setNotice(e.message))
    await refresh()
  }

  if (!project) {
    if (!error) return <main className="grid h-dvh place-content-center text-muted-foreground">正在加载…</main>
    const missing = error.code === 'not_found'
    return (
      <main className="grid h-dvh place-content-center justify-items-center gap-3 p-6 text-center">
        <h1 className="text-xl font-bold">{missing ? '找不到这个项目' : '项目没有加载出来'}</h1>
        <p className="max-w-md text-muted-foreground">
          {missing ? '链接可能不对，或者项目属于另一个浏览器。' : error.message}
        </p>
        <div className="flex gap-2">
          {!missing && <Button variant="outline" onClick={() => void refresh()}>重试</Button>}
          <Button onClick={() => navigate('/')}>返回首页</Button>
        </div>
      </main>
    )
  }

  const state = badge(project, run)
  const draft = run && draftSpec(run)
  const showDraft = tab === 'doc' && draft && !viewed
  const previous = shown ? project.versions.findLast(v => v.number < shown.number) : undefined

  async function restore() {
    if (!viewed) return
    setRestoring(true)
    await act(api.restore(viewed.id).then(() => setViewedId(null)))
    setRestoring(false)
  }
  return (
    <div className="flex h-dvh flex-col">
      <header className="flex items-center gap-3 border-b bg-card px-4 py-2">
        <Button variant="outline" onClick={() => navigate('/')}>← 首页</Button>
        <h1 className="min-w-0 flex-1 truncate font-bold">
          {project.title}
          {project.is_example && <span className="ml-2 rounded bg-secondary px-1.5 py-0.5 text-xs font-normal text-muted-foreground">示例</span>}
        </h1>
        {state && <span role="status" className={cn('rounded-full px-3 py-0.5 text-[13px] font-semibold whitespace-nowrap', TONE[state[0]])}>{state[1]}</span>}
        <Tabs value={side} onValueChange={v => setSide(v as 'chat' | 'app')} className="md:hidden">
          <TabsList>
            <TabsTrigger value="chat">对话</TabsTrigger>
            <TabsTrigger value="app">应用</TabsTrigger>
          </TabsList>
        </Tabs>
      </header>
      <div className="grid min-h-0 flex-1 md:grid-cols-[minmax(300px,380px)_1fr]">
        <div className={cn('min-h-0', side !== 'chat' && 'max-md:hidden')}>
          <Chat runs={project.runs} versions={project.versions} onRetry={() => act(api.retry(project.id))}>
            <Composer
              project={project}
              run={run}
              refresh={refresh}
              onSend={async content => void (await change(id => api.sendMessage(id, content)))}
            />
          </Chat>
        </div>
        <main className={cn('flex min-h-0 min-w-0 flex-col', side !== 'app' && 'max-md:hidden')}>
          <div className="flex items-center justify-between px-4 py-2.5">
            <Tabs value={tab} onValueChange={v => setTab(v as typeof tab)}>
              <TabsList>
                <TabsTrigger value="app">预览</TabsTrigger>
                <TabsTrigger value="doc">文档</TabsTrigger>
                <TabsTrigger value="code">代码</TabsTrigger>
              </TabsList>
            </Tabs>
            <div className="flex items-center gap-1">
              <ClearData
                disabled={!loaded.detail || shown?.status === 'pending'}
                onClear={() => {
                  clearAppData(project.id)
                  loaded.reload()
                }}
              />
              {/* A disabled button shows no tooltip, so the tooltip is around it. */}
              <span title={project.limit ?? '故意改坏代码，看它怎么发现并修好'}>
                <Button
                  variant="outline"
                  className="border-bad/40 text-bad hover:bg-bad-soft hover:text-bad"
                  disabled={breaking || Boolean(run) || viewed !== null || shown?.status !== 'ok' || project.limit !== null}
                  onClick={async () => {
                    setTab('app')
                    setBreaking(true)
                    await act(change(api.break))
                    setBreaking(false)
                  }}
                >
                  💥 弄坏它
                </Button>
              </span>
            </div>
          </div>
          {notice && <p role="alert" className="mx-4 mb-2 rounded-lg bg-bad-soft px-3 py-2 text-bad">{notice}</p>}
          {/* The key makes it scroll to the shown version when a small screen switches to this side. */}
          <VersionRail key={side} versions={project.versions} shownId={shown?.id} onSelect={setViewedId} />
          {viewed && (
            <div className="mx-4 mb-2 flex flex-wrap items-center gap-2 rounded-lg bg-run-soft px-3 py-2">
              <span className="mr-auto">正在查看版本 {viewed.number}</span>
              {canRestore(viewed) && !project.is_example && (
                <Button size="sm" disabled={Boolean(run) || restoring} onClick={restore}>恢复这个版本</Button>
              )}
              <Button size="sm" variant="outline" onClick={() => setViewedId(null)}>回到当前版本</Button>
            </div>
          )}
          <div className="relative mx-4 mb-4 min-h-0 flex-1 overflow-hidden rounded-xl border bg-white">
            {/* The app stays mounted behind the other tabs so that it keeps running. */}
            <div className={cn('h-full', tab !== 'app' && 'hidden')}>
              <Preview project={project} viewed={viewed} loaded={loaded} onReport={(id, report) => act(api.report(id, report))} />
            </div>
            {showDraft && <DocView spec={draft} draft />}
            {tab !== 'app' && !showDraft &&
              (loaded.detail ? (
                tab === 'doc' ? (
                  <DocView spec={loaded.detail.files['/SPEC.md']} draft={false} />
                ) : (
                  <CodeView key={loaded.detail.id} version={loaded.detail} previous={previous} />
                )
              ) : (
                <p className="grid h-full place-content-center text-muted-foreground">
                  {loaded.error || (shown ? '正在加载…' : '还没有生成版本')}
                </p>
              ))}
          </div>
        </main>
      </div>
    </div>
  )
}
