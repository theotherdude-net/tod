import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { counted } from '@/lib/utils'
import { generateRscScript, type ConfigChange } from '@/lib/configPanelTypes'

// A change here can cut the path that TOD itself uses to reach the router.
const CAN_CUT_OFF = /^\/(ip\/(address|route|firewall|service|dhcp-client)|interface|routing|system\/reboot)(\/|$)/

/** What will be sent, in words and as commands. TOD does not undo these by itself. */
export function ChangePreviewModal({ open, onOpenChange, changes, onConfirm, isApplying }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  changes: ConfigChange[]
  onConfirm: () => void
  isApplying: boolean
}) {
  const count = counted(changes.length, 'change', 'changes')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Send {count} to the router?</DialogTitle>
          <DialogDescription>They take effect at once, in this order. TOD does not undo them by itself.</DialogDescription>
        </DialogHeader>
        {changes.some((c) => CAN_CUT_OFF.test(c.path)) && (
          <p role="alert" className="text-sm text-warning">
            These changes can interrupt management access. Check the route back to TOD, and have another way to reach the router first.
          </p>
        )}
        <div className="max-h-80 space-y-4 overflow-y-auto text-sm">
          <ol className="list-decimal space-y-1.5 pl-5">
            {changes.map((change, i) => <li key={i} className="[overflow-wrap:anywhere]">{change.description}</li>)}
          </ol>
          <div>
            <p className="mb-1.5 text-text-secondary">As RouterOS commands</p>
            <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-elevated p-4 font-mono text-xs">{generateRscScript(changes)}</pre>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isApplying}>Cancel</Button>
          <Button onClick={onConfirm} disabled={isApplying || changes.length === 0}>{isApplying ? 'Sending…' : `Send ${count}`}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
