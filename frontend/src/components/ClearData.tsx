import { useState } from 'react'
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'

/** Deletes what the visitor saved in the app, after asking. */
export function ClearData({ disabled, onClear }: { disabled: boolean; onClear(): void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button variant="ghost" className="text-muted-foreground" disabled={disabled} onClick={() => setOpen(true)}>
        清空应用数据
      </Button>
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>清空应用数据？</AlertDialogTitle>
            <AlertDialogDescription>
              你在这个应用里保存的内容（例如待办事项、最高分）会被删除，无法找回。应用本身和历史版本不受影响。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                onClear()
                setOpen(false)
              }}
            >
              清空
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
