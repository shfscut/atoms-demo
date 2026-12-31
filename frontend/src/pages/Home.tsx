import { useEffect, useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'
import { cn } from '@/lib/utils'
import { navigate } from '@/lib/route'
import { MAX_PROMPT, type Home as HomeData, type ProjectSummary } from '@/lib/types'

const IDEAS = [
  ['贪吃蛇', '做一个贪吃蛇小游戏：方向键控制，显示得分，撞墙或撞到自己就结束，可以重新开始。'],
  ['番茄钟', '做一个番茄钟，25 分钟专注、5 分钟休息，记录今天完成了几个。'],
  ['待办清单', '做一个待办清单，可以按优先级筛选，刷新后数据还在。'],
  ['房贷计算器', '做一个房贷计算器，对比等额本息和等额本金。'],
]

interface ListProps {
  title: string
  note: string
  projects: ProjectSummary[]
  columns?: boolean // Examples stand side by side and need no date.
}

function ProjectList({ title, note, projects, columns = false }: ListProps) {
  return (
    <section className="mt-12">
      <h2 className="text-lg font-bold">{title}</h2>
      <p className="mb-3 text-muted-foreground">{note}</p>
      <ul className={cn('grid grid-cols-1 gap-2', columns && 'sm:grid-cols-3')}>
        {projects.map(p => (
          <li key={p.id}>
            <a
              href={`/p/${p.id}`}
              onClick={e => {
                if (e.metaKey || e.ctrlKey) return
                e.preventDefault()
                navigate(`/p/${p.id}`)
              }}
              className={cn('flex items-center gap-3 rounded-xl border bg-card px-4 py-3 hover:border-muted-foreground', columns && 'py-5')}
            >
              <b className="min-w-0 flex-1 truncate">{p.title}</b>
              {columns ? (
                <span className="text-[13px] text-muted-foreground">打开 →</span>
              ) : (
                <time className="text-[13px] text-muted-foreground" dateTime={p.created_at}>
                  {new Date(p.created_at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}
                </time>
              )}
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function Home() {
  const [data, setData] = useState<HomeData | null>(null)
  const [prompt, setPrompt] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.home().then(setData, (e: ApiError) => setError(e.message))
  }, [])

  const usedUp = Boolean(data?.limit)
  // The first answer brings the visitor's identity. A project started before that would belong to another one and be lost.
  const loading = !data && !error
  const tooLong = prompt.trim().length > MAX_PROMPT

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || loading) return
    setBusy(true)
    setError('')
    try {
      const { project_id } = await api.createProject(prompt)
      navigate(`/p/${project_id}`)
    } catch (e) {
      setError((e as ApiError).message)
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto max-w-[980px] px-4 pt-6 pb-16 sm:px-6">
      <div className="text-base font-bold">Atoms Demo</div>
      <h1 className="mt-10 text-3xl leading-tight font-bold tracking-tight sm:mt-16 sm:text-[44px]">
        说出想要的应用，
        <br />
        几分钟后就能用
      </h1>
      <p className="mt-3 max-w-xl text-base text-muted-foreground">
        描述需求，Emma 写清楚要做什么，Alex 写出应用并直接运行，Tina 逐项测试功能。出错时，它们会自己修好。
      </p>

      <form onSubmit={submit} className="mt-6 rounded-2xl border border-input bg-card p-4 focus-within:border-foreground">
        <textarea
          value={prompt}
          onChange={e => setPrompt(e.target.value)}
          aria-label="描述你想要的应用"
          placeholder="例如：做一个贪吃蛇小游戏，方向键控制，显示得分"
          className="block min-h-20 w-full resize-none bg-transparent text-base outline-none placeholder:text-muted-foreground"
        />
        <div className="mt-2 flex items-center gap-3">
          <span className="flex-1 text-[13px] text-muted-foreground" role="status">
            {tooLong
              ? `需求太长了，最多 ${MAX_PROMPT} 字`
              : usedUp
                ? `${data?.limit}。已有应用仍可使用。`
                : data && `今天还可以操作 ${data.remaining} 次`}
          </span>
          <Button type="submit" size="lg" disabled={busy || loading || usedUp || tooLong || !prompt.trim()}>
            {busy ? '正在开始…' : '开始生成'}
          </Button>
        </div>
      </form>
      {error && <p role="alert" className="mt-3 text-bad">{error}</p>}

      <div className="mt-3 flex flex-wrap gap-2">
        {IDEAS.map(([name, text]) => (
          <Button key={name} variant="outline" className="rounded-full bg-transparent text-muted-foreground" onClick={() => setPrompt(text)}>
            {name}
          </Button>
        ))}
      </div>

      {data && data.examples.length > 0 && (
        <ProjectList title="先看看成品" note="不用等，打开就能用，左侧能看到完整的开发和测试过程。也可以点“弄坏它”，看它自己修好。" projects={data.examples} columns />
      )}
      {data && data.projects.length > 0 && (
        <ProjectList title="我的项目" note="保存在这个浏览器对应的匿名身份下，清除 Cookie 后会找不回。" projects={data.projects} />
      )}
    </main>
  )
}
