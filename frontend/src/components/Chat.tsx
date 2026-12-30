import { useEffect, useRef } from 'react'
import { Button } from '@/components/ui/button'
import { isActive } from '@/lib/project'
import { describeRun, type Line } from '@/lib/steps'
import type { Run } from '@/lib/types'
import { cn } from '@/lib/utils'

const MARK = { ok: '✓', run: '●', bad: '!' }
const COLOR = { ok: 'text-ok', run: 'text-run animate-pulse', bad: 'text-bad' }

function Step({ line }: { line: Line }) {
  return (
    <li className={cn('grid grid-cols-[20px_1fr] gap-1.5 py-0.5', line.state === 'bad' && 'text-bad')}>
      <span className={cn('text-center font-bold', COLOR[line.state])} aria-hidden>{MARK[line.state]}</span>
      <span className="min-w-0 break-words">
        {line.text} {line.code && <code className="font-mono text-[12.5px]">{line.code}</code>}
      </span>
    </li>
  )
}

export function Chat({ runs, onStop }: { runs: Run[]; onStop(run: Run): void }) {
  const log = useRef<HTMLDivElement>(null)
  const active = runs.find(isActive)
  const size = runs.reduce((n, r) => n + 1 + r.events.length, 0)
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight })
  }, [size])

  return (
    <div className="flex h-full min-h-0 flex-col border-r bg-card">
      <div ref={log} className="min-h-0 flex-1 overflow-auto px-4 py-4" aria-live="polite">
        {runs.map(run => (
          <div key={run.id}>
            {run.prompt && (
              <p className="mb-4 ml-auto w-fit max-w-[90%] rounded-xl rounded-br-sm bg-secondary px-3 py-2 break-words whitespace-pre-wrap">
                {run.prompt}
              </p>
            )}
            {describeRun(run).map((block, i) => (
              <section key={i} className="mb-4">
                <h3 className="mb-1 font-semibold">
                  {block.who} <small className="text-xs font-normal text-muted-foreground">{block.note}</small>
                </h3>
                <ul>{block.lines.map((line, n) => <Step key={n} line={line} />)}</ul>
                {block.reply && <p className="mt-1 ml-6.5 whitespace-pre-wrap text-muted-foreground">{block.reply}</p>}
              </section>
            ))}
          </div>
        ))}
      </div>
      {active && (
        <div className="flex items-center gap-3 border-t p-3">
          <span className="flex-1 text-[13px] text-muted-foreground">生成一般需要 1 到 4 分钟，可以离开这个页面</span>
          <Button variant="outline" onClick={() => onStop(active)}>停止</Button>
        </div>
      )}
    </div>
  )
}
