import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { toast } from '@/components/ui/toast'
import { useImpact } from '@/hooks/useImpact'
import { maintenanceApi } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { firmwareApi, type DeviceFirmwareStatus } from '@/lib/firmwareApi'
import { counted, dateTimeField, formatDateTime } from '@/lib/utils'
import { GatewayImpact } from '../operations/BulkRun'
import { RouterChoice } from '../operations/RouterChoice'
import type { Shown } from './UpgradeProgressModal'

/** Routers that share one channel and one release to move to. */
export interface Offer {
  version: string
  channel: string
  devices: DeviceFirmwareStatus[]
}

const major = (version: string | null) => version?.split('.')[0]

export function UpgradeDialog({ tenantId, offer, onStarted, onClose }: {
  tenantId: string
  offer: Offer
  onStarted: (shown: Shown) => void
  onClose: () => void
}) {
  const client = useQueryClient()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [reviewing, setReviewing] = useState(false)
  const [accepted, setAccepted] = useState(false)
  const [typed, setTyped] = useState('')
  const [schedule, setSchedule] = useState('')

  const devices = offer.devices.filter(d => selected.has(d.id))
  const ids = devices.map(d => d.id)
  const many = devices.length > 1
  const amount = counted(devices.length, 'router', 'routers')
  const impact = useImpact(tenantId, ids, reviewing)
  const windows = useQuery({
    queryKey: ['upgrade-windows', tenantId],
    queryFn: () => maintenanceApi.list(tenantId),
    enabled: reviewing,
  })
  const available = windows.data?.filter(w =>
    Date.parse(w.start_at) > Date.now() && (!w.device_ids.length || ids.every(id => w.device_ids.includes(id)))) ?? []
  const crosses = devices.some(d => d.routeros_version && major(d.routeros_version) !== major(offer.version))
  const challenge = many ? String(devices.length) : crosses ? devices[0].hostname : ''

  const start = useMutation({
    mutationFn: async (): Promise<Shown> => {
      const request = {
        target_version: offer.version,
        channel: offer.channel,
        scheduled_at: schedule ? new Date(schedule).toISOString() : null,
        confirmed_major_upgrade: crosses && accepted,
      }
      return many
        ? { group: (await firmwareApi.startMassUpgrade(tenantId, { ...request, device_ids: ids })).rollout_group_id }
        : { job: (await firmwareApi.startUpgrade(tenantId, { ...request, device_id: ids[0], architecture: devices[0].architecture ?? '' })).job_id }
    },
    onSuccess: shown => {
      for (const key of ['firmware-overview', 'upgrade-jobs']) void client.invalidateQueries({ queryKey: [key] })
      if (schedule) {
        toast({ title: 'Upgrade scheduled' })
        onClose()
      } else onStarted(shown)
    },
  })
  const late = !!schedule && !(Date.parse(schedule) > Date.now())

  return (
    <Dialog open onOpenChange={open => !open && !start.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{reviewing ? `Upgrade ${amount} to` : 'Upgrade to'} RouterOS {offer.version}</DialogTitle>
        </DialogHeader>
        {!reviewing ? (
          <div className="space-y-5 text-sm">
            <p className="text-text-secondary">Try one router first if this release is new to you.</p>
            <RouterChoice hideStatus devices={offer.devices} selected={selected} onChange={setSelected} />
            <div className="flex justify-end">
              <Button disabled={!devices.length} onClick={() => setReviewing(true)}>Review {amount}</Button>
            </div>
          </div>
        ) : (
          <div className="space-y-5 text-sm">
            <p>
              TOD backs up each router, installs the release and restarts it. Anything behind a router loses its connection while it restarts.
              {many && ' Routers go one at a time, and the rest wait if one fails.'}
            </p>
            <ul className="max-h-40 divide-y divide-border-subtle overflow-y-auto border-y border-border-subtle">
              {devices.map(d => (
                <li key={d.id} className="flex gap-3 py-2 pr-3">
                  <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{d.hostname}</span>
                  <span className="text-text-secondary">from {d.routeros_version}</span>
                </li>
              ))}
            </ul>
            <GatewayImpact impact={impact.data} failed={impact.isError} ids={ids} />
            {crosses && (
              <label className="flex cursor-pointer items-start gap-3 text-error">
                <Checkbox checked={accepted} onCheckedChange={on => setAccepted(on === true)} />
                This moves to a new major version, which can break existing configuration. I have read MikroTik’s migration notes.
              </label>
            )}
            <div>
              <Label htmlFor="upgrade-start">Start ({Intl.DateTimeFormat().resolvedOptions().timeZone.replaceAll('_', ' ')}). Leave empty to start now.</Label>
              <Input id="upgrade-start" type="datetime-local" step="1" className="mt-2 max-w-64" value={schedule} onChange={e => setSchedule(e.target.value)} />
              {late && <p className="mt-2 text-error">Choose a time that is still to come.</p>}
              {available.length > 0 ? (
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <span className="text-text-secondary">Or start with a maintenance window. An upgrade can run past its end.</span>
                  {available.map(w => (
                    <Button key={w.id} variant="secondary" size="sm" onClick={() => setSchedule(dateTimeField(w.start_at, true))}>{w.name}, {formatDateTime(w.start_at)}</Button>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-text-secondary">
                  A <Link to="/maintenance" className="text-accent underline">maintenance window</Link> can keep the restart from raising alerts.
                </p>
              )}
            </div>
            {challenge && (
              <div>
                <Label htmlFor="upgrade-confirm">Type {challenge} to confirm</Label>
                <Input id="upgrade-confirm" className="mt-2 max-w-64" autoComplete="off" value={typed} onChange={e => setTyped(e.target.value)} />
              </div>
            )}
            {start.isError && <p role="alert" className="text-error">{getErrorMessage(start.error, 'The upgrade did not start.')}</p>}
            <div className="flex justify-between gap-2">
              <Button variant="secondary" disabled={start.isPending} onClick={() => { setTyped(''); setAccepted(false); setReviewing(false) }}>Back</Button>
              <Button onClick={() => start.mutate()}
                disabled={!impact.isSuccess || impact.isFetching || start.isPending || typed !== challenge || late || (crosses && !accepted)}>
                {start.isPending ? 'Starting…' : `${schedule ? 'Schedule' : 'Upgrade'} ${amount}`}
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
