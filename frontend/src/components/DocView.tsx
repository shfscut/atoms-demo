import type { VersionDetail } from '@/lib/types'

export function DocView({ version }: { version: VersionDetail }) {
  const spec = version.files['/SPEC.md']
  if (!spec) return <p className="grid h-full place-content-center text-muted-foreground">这个版本没有需求文档</p>
  return <article className="h-full overflow-auto p-6 whitespace-pre-wrap">{spec}</article>
}
