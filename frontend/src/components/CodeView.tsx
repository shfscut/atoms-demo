import { useState } from 'react'
import type { VersionDetail } from '@/lib/types'
import { cn } from '@/lib/utils'

export function CodeView({ version }: { version: VersionDetail }) {
  const paths = Object.keys(version.files).filter(p => p !== '/SPEC.md').sort()
  const [chosen, setChosen] = useState('/src/App.tsx')
  const path = paths.includes(chosen) ? chosen : paths[0]

  return (
    <div className="flex h-full max-sm:flex-col">
      <nav aria-label="文件" className="shrink-0 overflow-auto border-b p-2 max-sm:flex sm:w-52 sm:border-r sm:border-b-0">
        {paths.map(p => (
          <button
            key={p}
            onClick={() => setChosen(p)}
            aria-current={p === path || undefined}
            className={cn(
              'block shrink-0 rounded-md px-2 py-1 text-left font-mono text-[12.5px] break-all hover:bg-accent sm:w-full',
              p === path && 'bg-accent font-semibold',
            )}
          >
            {p.replace('/src/', '')}
          </button>
        ))}
      </nav>
      <pre key={path} tabIndex={0} className="min-h-0 min-w-0 flex-1 overflow-auto p-4 font-mono text-[12.5px] leading-relaxed">
        {version.files[path]}
      </pre>
    </div>
  )
}
