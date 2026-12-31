import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { toast } from '@/components/ui/toast'
import { maintenanceApi, type MaintenanceWindow } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { cn, counted, formatDateTime } from '@/lib/utils'
import { MaintenanceForm } from './MaintenanceForm'
import { refreshMaintenance } from './refreshMaintenance'

const PAST = 20

/** Now, then what comes next, then what is over, newest first. */
function sorted(windows: MaintenanceWindow[]) {
  const now = Date.now()
  const start = (w: MaintenanceWindow) => Date.parse(w.start_at)
  const over = (w: MaintenanceWindow) => Date.parse(w.end_at) < now
  return {
    active: windows.filter(w => start(w) <= now && !over(w)),
    upcoming: windows.filter(w => start(w) > now).sort((a, b) => start(a) - start(b)),
    past: windows.filter(over).sort((a, b) => start(b) - start(a)).slice(0, PAST),
  }
}

export function MaintenanceList({ tenantId }: { tenantId: string }) {
  const client = useQueryClient()
  const [form, setForm] = useState<MaintenanceWindow | 'new' | null>(null)
  const windows = useQuery({
    queryKey: ['maintenance-windows', tenantId],
    queryFn: () => maintenanceApi.list(tenantId),
    refetchInterval: 30_000,
    retry: false,
  })
  const change = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<unknown>; done: string }) => { await run() },
    onSuccess: (_, { done }) => {
      toast({ title: done })
      refreshMaintenance(client, tenantId)
    },
    onError: err => toast({ title: 'That did not go through', description: getErrorMessage(err), variant: 'destructive' }),
  })

  const { active, upcoming, past } = sorted(windows.data ?? [])
  const section = (title: string, rows: MaintenanceWindow[], running = false) => rows.length > 0 && (
    <section className="mt-8" aria-label={title}>
      <h2 className="mb-2 font-semibold">{title}</h2>
      <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
        {rows.map(w => (
          <li key={w.id} className={cn('flex flex-wrap items-center gap-x-4 gap-y-2 pr-4 hover:bg-elevated/60', running && 'max-sm:pb-3')}>
            <button type="button" className="min-w-0 flex-1 basis-64 py-3.5 pl-6 text-left [overflow-wrap:anywhere]" onClick={() => setForm(w)}>
              <span className="block font-medium">{w.name}</span>{' '}
              <span className="mt-0.5 block text-sm text-text-secondary">
                {formatDateTime(w.start_at)} to {formatDateTime(w.end_at)}
              </span>{' '}
              <span className="block text-sm text-text-secondary">
                {w.device_ids.length ? counted(w.device_ids.length, 'device', 'devices') : 'All devices'}, {w.suppress_alerts ? 'alerts held' : 'alerts still sent'}
                {w.notes && `. ${w.notes}`}
              </span>
            </button>
            {running && (
              <Button size="sm" variant="secondary" className="max-sm:ml-6" aria-label={`End ${w.name} now`} disabled={change.isPending} onClick={async () => {
                if (await confirmAction('End this maintenance now? Alerts start again.', w.name)) {
                  change.mutate({ run: () => maintenanceApi.update(tenantId, w.id, { end_at: new Date().toISOString() }), done: 'Maintenance ended' })
                }
              }}>End now</Button>
            )}
            <Button size="icon" variant="ghost" aria-label={'Delete ' + w.name} disabled={change.isPending} onClick={async () => {
              if (await confirmAction(running ? 'Delete this maintenance? Alerts start again, and this can’t be undone.' : 'Delete this maintenance? This can’t be undone.', w.name)) {
                change.mutate({ run: () => maintenanceApi.delete(tenantId, w.id), done: 'Maintenance deleted' })
              }
            }}><Trash2 className="size-4" /></Button>
          </li>
        ))}
      </ul>
    </section>
  )

  return (
    <>
      <div className="mt-5"><Button onClick={() => setForm('new')}>Plan maintenance</Button></div>
      {windows.isError && !windows.data ? (
        <p role="alert" className="mt-6">
          {getErrorMessage(windows.error, 'The maintenance list did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void windows.refetch()}>Try again</Button>
        </p>
      ) : !windows.data ? <p role="status" className="mt-6 text-text-secondary">Loading…</p>
        : !windows.data.length && <p className="mt-6 text-text-secondary">No maintenance is planned.</p>}
      {section('Now', active, true)}
      {section('Coming up', upcoming)}
      {section('Past', past)}
      {form && (
        <MaintenanceForm open tenantId={tenantId} editWindow={form === 'new' ? null : form} onOpenChange={open => { if (!open) setForm(null) }} />
      )}
    </>
  )
}
