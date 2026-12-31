import { useEffect, useRef, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { describeRun, lastError, type Line } from '@/lib/steps'
import type { Run, RunKind, Version } from '@/lib/types'
import { cn } from '@/lib/utils'

const MARK = { ok: '✓', run: '●', bad: '!' }
const COLOR = { ok: 'text-ok', run: 'text-run animate-pulse', bad: 'text-bad' }

// A retry carries the original request along, but that is not what the visitor said.
const said = (run: Run) => ({ retry: '再试一次', break: '💥 弄坏它' } as Partial<Record<RunKind, string>>)[run.kind] ?? run.prompt

function Step({ line }: { line: Line }) {
  return (
    <li className={cn('grid grid-cols-[20px_1fr] gap-1.5 py-0.5', line.state === 'bad' && 'text-bad')}>
      <span className={cn('text-center font-bold', COLOR[line.state])} aria-hidden>{MARK[line.state]}</span>
      <span className="min-w-0 break-words">
        {line.text} {line.code && <code className="font-mono text-[12.5px]">{line.code}</code>}
        {line.detail && (
          <span className="mt-1 block max-h-40 overflow-auto rounded-lg bg-bad-soft px-2.5 py-2 font-mono text-[12.5px] whitespace-pre-wrap">
            {line.detail}
          </span>
        )}
      </span>
    </li>
  )
}

interface ChatProps {
  runs: Run[]
  versions: Version[]
  onRetry(): void
  children: ReactNode
}

export function Chat({ runs, versions, onRetry, children }: ChatProps) {
  const last = runs.at(-1)
  const canRetry = last && ['failed', 'interrupted'].includes(last.status) && lastError(last) !== null
  const log = useRef<HTMLDivElement>(null)
  const size = runs.reduce((n, r) => n + 1 + r.events.length, 0)
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight })
  }, [size])

  return (
    <div className="flex h-full min-h-0 flex-col border-r bg-card">
      <div ref={log} className="min-h-0 flex-1 overflow-auto px-4 py-4" aria-live="polite">
        {runs.map(run => (
          <div key={run.id}>
            {said(run) && (
              <p className="mb-4 ml-auto w-fit max-w-[90%] rounded-xl rounded-br-sm bg-secondary px-3 py-2 break-words whitespace-pre-wrap">
                {said(run)}
              </p>
            )}
            {describeRun(run, versions).map((block, i) => (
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
        {canRetry && <Button variant="outline" className="ml-6.5" onClick={onRetry}>再试一次</Button>}
      </div>
      {children}
    </div>
  )
}
