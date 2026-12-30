import { Fragment, useEffect, useRef } from 'react'
import type { Version } from '@/lib/types'
import { cn } from '@/lib/utils'

const LABEL = { generate: '生成', edit: '修改', repair: '自动修复', break: '人为破坏', restore: '恢复' }
const isBad = (v: Version) => v.status === 'error' || v.source === 'break'

interface Props {
  versions: Version[]
  shownId?: string
  onSelect(id: string): void
}

/** Versions as beads on a line: green ran fine, a red diamond is broken, a dashed line crosses the break. */
export function VersionRail({ versions, shownId, onSelect }: Props) {
  const shown = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    // Chrome returns a promise here, which must not become the effect's cleanup.
    void shown.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [shownId])
  if (!versions.length) return null
  return (
    <ol className="flex shrink-0 items-start overflow-x-auto px-4 pb-2.5" aria-label="版本历史">
      {versions.map((v, i) => (
        <Fragment key={v.id}>
          {i > 0 && (
            <li
              aria-hidden
              className={cn(
                'mt-2.5 -mx-[22px] w-11 shrink-0 border-t-2',
                isBad(v) || isBad(versions[i - 1]) ? 'border-dashed border-bad' : 'border-ok',
              )}
            />
          )}
          <li>
            <button
              ref={v.id === shownId ? shown : undefined}
              onClick={() => onSelect(v.id)}
              aria-current={v.id === shownId || undefined}
              title={`查看版本 ${v.number}`}
              className={cn(
                'flex min-w-[74px] cursor-pointer flex-col items-center rounded-md pb-0.5 text-xs leading-tight text-muted-foreground hover:text-foreground',
                v.id === shownId && 'font-bold text-foreground',
              )}
            >
            <span
              className={cn(
                'mt-1 mb-1.5 size-[13px] rounded-full border-[3px] border-background ring-2',
                isBad(v) ? 'rotate-45 rounded-[3px] bg-bad ring-bad' : v.status === 'ok' ? 'bg-ok ring-ok' : 'bg-background ring-run',
              )}
            />
            版本 {v.number}
            <span>{v.status === 'pending' ? '验证中' : v.status === 'unverified' ? '未验证' : LABEL[v.source]}</span>
            </button>
          </li>
        </Fragment>
      ))}
    </ol>
  )
}
