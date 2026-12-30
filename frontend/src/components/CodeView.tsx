import { useMemo, useState } from 'react'
import { compareFiles, diffRows, type Row } from '@/lib/diff'
import type { Version, VersionDetail } from '@/lib/types'
import { useVersion } from '@/lib/useVersion'
import { cn } from '@/lib/utils'

const STATE = {
  same: null,
  added: { mark: '+', label: '新增', tone: 'text-ok' },
  removed: { mark: '−', label: '删除', tone: 'text-bad' },
  changed: { mark: '•', label: '有改动', tone: 'text-run' },
}
const ROW = { ' ': '', '+': 'bg-ok-soft', '-': 'bg-bad-soft' }

interface Props {
  version: VersionDetail
  previous?: Version // The version just before this one, to compare with.
}

/** Shows the code of a version, with its changes marked. */
export function CodeView({ version, previous }: Props) {
  const [comparing, setComparing] = useState(true)
  const earlier = useVersion(previous?.id)
  const before = comparing && previous ? (earlier.detail?.files ?? null) : null
  const files = useMemo(() => compareFiles(before, version.files), [before, version.files])
  const [chosen, setChosen] = useState<string | null>(null)
  // Start with something that changed.
  const file = files.find(f => f.path === chosen) ?? files.find(f => f.state !== 'same') ?? files.find(f => f.path === '/src/App.tsx') ?? files[0]
  const path = file?.path ?? ''
  const rows = useMemo<Row[]>(() => {
    const after = version.files[path] ?? ''
    return diffRows(before ? (before[path] ?? '') : after, after)
  }, [before, version.files, path])

  return (
    <div className="flex h-full flex-col">
      {previous && (
        <label className="flex shrink-0 items-center gap-2 border-b px-4 py-2 text-[13px]">
          <input type="checkbox" checked={comparing} onChange={e => setComparing(e.target.checked)} />
          标出与版本 {previous.number} 的差异
          {comparing && earlier.error && <span className="text-bad">{earlier.error}</span>}
          {before && files.every(f => f.state === 'same') && <span className="text-muted-foreground">代码没有变化</span>}
        </label>
      )}
      <div className="flex min-h-0 flex-1 max-sm:flex-col">
        <nav aria-label="文件" className="shrink-0 overflow-auto border-b p-2 max-sm:flex sm:w-52 sm:border-r sm:border-b-0">
          {files.map(({ path: p, state }) => (
            <button
              key={p}
              onClick={() => setChosen(p)}
              aria-current={p === path || undefined}
              className={cn(
                'flex shrink-0 items-start gap-2 rounded-md px-2 py-1 text-left font-mono text-[12.5px] hover:bg-accent sm:w-full',
                p === path && 'bg-accent font-semibold',
              )}
            >
              <span className={cn('min-w-0 flex-1 break-all', state === 'removed' && 'line-through')}>{p.replace('/src/', '')}</span>
              {STATE[state] && <span title={STATE[state].label} aria-label={STATE[state].label} className={STATE[state].tone}>{STATE[state].mark}</span>}
            </button>
          ))}
        </nav>
        <pre key={path} tabIndex={0} className="min-h-0 min-w-0 flex-1 overflow-auto py-3 font-mono text-[12.5px] leading-relaxed">
          <code className="block w-max min-w-full">
            {rows.map(({ mark, text }, i) => (
              <span key={i} className={cn('block px-3', ROW[mark])}>
                {before && <span className="mr-2 inline-block w-[1ch] text-muted-foreground select-none">{mark}</span>}
                {text || ' '}
              </span>
            ))}
          </code>
        </pre>
      </div>
    </div>
  )
}
