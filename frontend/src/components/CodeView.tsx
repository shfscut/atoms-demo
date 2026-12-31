import { ChevronRight, FileCode } from 'lucide-react'
import { useMemo, useState } from 'react'
import { compareFiles, diffRows, fileTree, type Row, type TreeNode } from '@/lib/diff'
import { highlight } from '@/lib/highlight'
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

interface TreeProps {
  nodes: TreeNode[]
  open: string
  depth?: number
  onOpen(path: string): void
}

function Tree({ nodes, open, depth = 0, onOpen }: TreeProps) {
  const [closed, setClosed] = useState<string[]>([])
  return (
    <ul>
      {nodes.map(({ name, path, state, children }) => {
        const expanded = children && !closed.includes(path)
        // An open folder shows its changes itself.
        const mark = expanded ? null : STATE[state]
        return (
          <li key={path}>
            <button
              onClick={() => (children ? setClosed(expanded ? [...closed, path] : closed.filter(p => p !== path)) : onOpen(path))}
              aria-expanded={children && expanded}
              aria-current={path === open || undefined}
              title={name}
              style={{ paddingLeft: 6 + depth * 14 }}
              className={cn(
                'flex w-full items-center gap-1.5 rounded-md py-1 pr-2 text-left text-[13px] hover:bg-accent',
                path === open && 'bg-accent font-semibold',
              )}
            >
              {children ? (
                <ChevronRight aria-hidden className={cn('size-3.5 shrink-0 text-muted-foreground transition-transform', expanded && 'rotate-90')} />
              ) : (
                <FileCode aria-hidden className="size-3.5 shrink-0 text-run" />
              )}
              <span className={cn('min-w-0 flex-1 truncate', state === 'removed' && 'line-through')}>{name}</span>
              {mark && <span title={mark.label} aria-label={mark.label} className={mark.tone}>{mark.mark}</span>}
            </button>
            {expanded && <Tree nodes={children} open={open} depth={depth + 1} onOpen={onOpen} />}
          </li>
        )
      })}
    </ul>
  )
}

/** Adds line numbers and colours. Removed lines come from the earlier text, all others from the later one. */
function decorate(rows: Row[], before: string, after: string, path: string) {
  const [old, now] = [highlight(before, path), highlight(after, path)]
  let [o, n] = [0, 0]
  return rows.map(({ mark, text }) => {
    const spans = (mark === '-' ? old[o] : now[n]) ?? [{ text, tone: '' }]
    if (mark !== '+') o++
    if (mark !== '-') n++
    return { mark, spans, number: mark === '-' ? '' : n }
  })
}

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
  const tree = useMemo(() => fileTree(files), [files])
  const rows = useMemo(() => {
    const after = version.files[path] ?? ''
    const old = before ? (before[path] ?? '') : after
    return decorate(diffRows(old, after), old, after, path)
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
        <nav aria-label="文件" className="shrink-0 overflow-auto border-b p-2 max-sm:max-h-44 sm:w-52 sm:border-r sm:border-b-0">
          <Tree nodes={tree} open={path} onOpen={setChosen} />
        </nav>
        <pre key={path} tabIndex={0} className="min-h-0 min-w-0 flex-1 overflow-auto py-3 font-mono text-[12.5px] leading-relaxed">
          <code className="block w-max min-w-full">
            {rows.map(({ mark, spans, number }, i) => (
              <span key={i} className={cn('block pr-3', ROW[mark])}>
                <span className="mr-3 inline-block w-[5ch] text-right text-muted-foreground/70 select-none">{number}</span>
                {before && <span className="mr-2 inline-block w-[1ch] text-muted-foreground select-none">{mark}</span>}
                {spans.map((span, n) => <span key={n} className={span.tone}>{span.text}</span>)}
                {'\n'}
              </span>
            ))}
          </code>
        </pre>
      </div>
    </div>
  )
}
