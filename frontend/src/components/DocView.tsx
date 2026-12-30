import Markdown from 'react-markdown'

/** Shows a spec. The text comes from a model, so raw HTML, links and images are not rendered. */
export function DocView({ spec, draft }: { spec: string | undefined; draft: boolean }) {
  if (!spec) return <p className="grid h-full place-content-center text-muted-foreground">这个版本没有需求文档</p>
  return (
    <article className="h-full overflow-auto px-6 py-5 leading-relaxed [&_h1]:text-xl [&_h1]:font-bold [&_h2]:mt-5 [&_h2]:mb-1 [&_h2]:text-base [&_h2]:font-bold [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5">
      <div className="mx-auto max-w-2xl">
        <p className="mb-4 text-[13px] text-muted-foreground">
          {draft ? 'Emma 刚写好，Alex 正在照着开发。' : '由 Emma 编写，随版本一起保存。'}想调整需求，直接在对话里说。
        </p>
        <Markdown disallowedElements={['a', 'img']} unwrapDisallowed>{spec}</Markdown>
      </div>
    </article>
  )
}
