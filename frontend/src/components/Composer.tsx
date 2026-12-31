import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'
import { openCrash } from '@/lib/steps'
import { MAX_PROMPT, type Project, type Run } from '@/lib/types'

interface Props {
  project: Project
  run: Run | undefined
  refresh(): Promise<void>
  onSend(content: string): Promise<void>
}

export function Composer({ project, run, refresh, onSend }: Props) {
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)

  const usedUp = project.remaining === 0
  const tooLong = text.trim().length > MAX_PROMPT
  const blocked = Boolean(run) || sending || usedUp || tooLong || !text.trim()

  async function submit(event?: FormEvent) {
    event?.preventDefault()
    if (blocked) return
    setSending(true)
    setError('')
    try {
      await onSend(text)
      setText('')
    } catch (e) {
      setError((e as ApiError).message)
    }
    await refresh()
    setSending(false)
  }

  let hint = `今天还可以操作 ${project.remaining} 次`
  if (run && openCrash(run)) hint = '修好后会自动打开'
  else if (run) hint = project.current_version_id ? '修改时仍可使用现在的版本' : '一般需要 1 到 4 分钟，可以离开这个页面'
  else if (project.is_example) hint = '修改时会先复制一份到你的项目'
  else if (tooLong) hint = `要求太长了，最多 ${MAX_PROMPT} 字`
  else if (usedUp) hint = '今天的次数已用完，明天 0 点恢复。已有应用仍可使用。'

  return (
    <form onSubmit={submit} className="border-t p-3">
      {error && <p role="alert" className="mb-2 text-bad">{error}</p>}
      <textarea
        value={text}
        onChange={e => setText(e.target.value)}
        onKeyDown={e => {
          // Enter also confirms a word in a Chinese input method, which must not send.
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            void submit()
          }
        }}
        aria-label="输入修改要求"
        placeholder="想改什么？例如：加一个暂停按钮"
        className="mb-2 block h-16 w-full resize-none rounded-lg border border-input px-3 py-2 outline-none focus-visible:border-foreground max-md:text-base"
      />
      <div className="flex items-center gap-2">
        <span className="flex-1 text-[12.5px] text-muted-foreground">{hint}</span>
        {run && (
          <Button type="button" variant="outline" onClick={() => void api.stop(run.id).then(refresh, refresh)}>
            停止
          </Button>
        )}
        <Button type="submit" disabled={blocked}>发送</Button>
      </div>
    </form>
  )
}
