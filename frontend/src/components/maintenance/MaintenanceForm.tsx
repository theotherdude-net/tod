import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { toast } from '@/components/ui/toast'
import { deviceGroupsApi, maintenanceApi, type MaintenanceWindow, type MaintenanceWindowCreate } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { deviceTargets } from '@/lib/routerTargets'
import { dateTimeField } from '@/lib/utils'
import { RouterChoice } from '../operations/RouterChoice'
import { refreshMaintenance } from './refreshMaintenance'

interface MaintenanceFormProps {
  tenantId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  editWindow?: MaintenanceWindow | null
  initialIds?: Set<string>
}

const nextHour = (more: number) => dateTimeField((Math.floor(Date.now() / 36e5) + 1 + more) * 36e5)

export function MaintenanceForm({ open, ...rest }: MaintenanceFormProps) {
  return (
    <Dialog open={open} onOpenChange={rest.onOpenChange}>
      <DialogContent className="max-h-[90dvh] max-w-xl overflow-y-auto">
        <DialogHeader><DialogTitle>{rest.editWindow ? 'Change maintenance' : 'Plan maintenance'}</DialogTitle></DialogHeader>
        <Fields {...rest} />
      </DialogContent>
    </Dialog>
  )
}

function Fields({ tenantId, onOpenChange, editWindow: editing, initialIds }: Omit<MaintenanceFormProps, 'open'>) {
  const client = useQueryClient()
  const [name, setName] = useState(editing?.name ?? '')
  const [start, setStart] = useState(() => (editing ? dateTimeField(editing.start_at) : nextHour(0)))
  const [end, setEnd] = useState(() => (editing ? dateTimeField(editing.end_at) : nextHour(1)))
  const [quiet, setQuiet] = useState(editing?.suppress_alerts ?? true)
  const [notes, setNotes] = useState(editing?.notes ?? '')
  const [selected, setSelected] = useState(() => new Set(editing ? editing.device_ids : initialIds))
  const [some, setSome] = useState(selected.size > 0)
  const [problem, setProblem] = useState('')

  const devices = useQuery({
    queryKey: ['devices', tenantId, 'maintenance-form'],
    queryFn: ({ signal }) => deviceTargets(tenantId, signal),
    enabled: some,
    retry: false,
  })
  const groups = useQuery({ queryKey: ['device-groups', tenantId], queryFn: () => deviceGroupsApi.list(tenantId), enabled: some })
  const save = useMutation({
    mutationFn: async (data: MaintenanceWindowCreate) => {
      if (editing) await maintenanceApi.update(tenantId, editing.id, data)
      else await maintenanceApi.create(tenantId, data)
    },
    onSuccess: () => {
      toast({ title: 'Maintenance saved' })
      refreshMaintenance(client, tenantId)
      onOpenChange(false)
    },
  })

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const wrong = !name.trim() ? 'Give the work a name.'
      : !start || !end ? 'Choose when it starts and ends.'
        : new Date(end) <= new Date(start) ? 'It must end after it starts.'
          : some && !selected.size ? 'Choose at least one device, or all of them.' : ''
    setProblem(wrong)
    if (wrong) return
    save.mutate({
      name: name.trim(),
      device_ids: some ? [...selected] : [],
      start_at: new Date(start).toISOString(),
      end_at: new Date(end).toISOString(),
      suppress_alerts: quiet,
      notes: notes.trim(),
    })
  }

  return (
    <form onSubmit={submit} className="space-y-5 text-sm">
      <div>
        <Label htmlFor="mw-name">Name</Label>
        <Input id="mw-name" className="mt-2" value={name} onChange={e => setName(e.target.value)} placeholder="Replace the Harbor Point switch" />
      </div>
      <div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <Label htmlFor="mw-start">Start</Label>
            <Input id="mw-start" className="mt-2" type="datetime-local" value={start} onChange={e => setStart(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="mw-end">End</Label>
            <Input id="mw-end" className="mt-2" type="datetime-local" value={end} onChange={e => setEnd(e.target.value)} />
          </div>
        </div>
        <p className="mt-2 text-text-muted">Times are in {Intl.DateTimeFormat().resolvedOptions().timeZone.replaceAll('_', ' ')}.</p>
      </div>
      <fieldset className="space-y-3">
        <legend className="sr-only">Devices</legend>
        {[['All devices', false], ['Only some devices', true]].map(([word, value]) => (
          <label key={String(word)} className="flex cursor-pointer items-center gap-3">
            <input type="radio" name="mw-devices" className="accent-[hsl(var(--accent))]" checked={some === value} onChange={() => setSome(value as boolean)} />
            {word}
          </label>
        ))}
        {some && (devices.isError ? (
          <p role="alert">
            {getErrorMessage(devices.error, 'The device list did not load.')}{' '}
            <Button type="button" size="sm" variant="secondary" onClick={() => void devices.refetch()}>Try again</Button>
          </p>
        ) : devices.data
          ? <RouterChoice devices={devices.data} groups={groups.data} selected={selected} onChange={setSelected} />
          : <p role="status" className="text-text-secondary">Loading devices…</p>)}
      </fieldset>
      <label className="flex cursor-pointer items-start gap-3">
        <Checkbox checked={quiet} onCheckedChange={on => setQuiet(on === true)} />
        Hold alerts for these devices until it ends
      </label>
      <div>
        <Label htmlFor="mw-notes">Notes</Label>
        <Input id="mw-notes" className="mt-2" value={notes} onChange={e => setNotes(e.target.value)} placeholder="Reason or ticket number" />
      </div>
      {(problem || save.isError) && (
        <p role="alert" className="text-error">{problem || getErrorMessage(save.error, 'The maintenance was not saved.')}</p>
      )}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" disabled={save.isPending} onClick={() => onOpenChange(false)}>Cancel</Button>
        <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save'}</Button>
      </div>
    </form>
  )
}
