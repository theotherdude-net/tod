import { useEffect, useState } from 'react'
import { useUIStore } from '@/lib/store'
import { useRequest, type Request } from './confirm-action'
import { useRouterState } from '@tanstack/react-router'
import { Button } from './button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from './dialog'
import { Input } from './input'

export function ConfirmationHost() {
  const request = useRequest((s) => s.current)
  const tenant = useUIStore((s) => s.selectedTenantId)
  const url = useRouterState({ select: (s) => s.location.href })
  useEffect(() => () => useRequest.getState().current?.finish(false), [url, tenant])
  return request && <Prompt {...request} />
}

function Prompt({ message, name, action, finish }: Request) {
  const [typed, setTyped] = useState('')
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) finish(false)
      }}
    >
      <DialogContent>
        <DialogTitle>Confirm action</DialogTitle>
        <DialogDescription className="whitespace-pre-wrap [overflow-wrap:anywhere]">
          {message}
        </DialogDescription>
        {name && (
          <label className="text-sm">
            Type <strong>{name}</strong> to confirm
            <Input autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
          </label>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => finish(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={!!name && typed !== name}
            onClick={() => finish(true)}
          >
            {action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
