import { Button } from '@/components/ui/button'
import { counted } from '@/lib/utils'

/** Changes made on the page and not sent to the router. Nothing is drawn while there are none. */
export function UnsentChanges({ panel, onReview }: {
  panel: { pendingChanges: unknown[]; isApplying: boolean; clearChanges: () => void }
  onReview: () => void
}) {
  const count = panel.pendingChanges.length
  if (!count) return null
  return (
    <div role="status" className="fixed inset-x-4 bottom-5 z-40 mx-auto flex w-fit max-w-full flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl border border-border-default bg-elevated py-2 pl-5 pr-2 text-sm shadow-xl">
      {panel.isApplying ? 'Sending to the router…' : `${counted(count, 'change', 'changes')} not sent yet`}
      <span className="flex gap-1">
        <Button size="sm" variant="ghost" disabled={panel.isApplying} onClick={panel.clearChanges}>Discard</Button>
        <Button size="sm" disabled={panel.isApplying} onClick={onReview}>Review and send</Button>
      </span>
    </div>
  )
}
