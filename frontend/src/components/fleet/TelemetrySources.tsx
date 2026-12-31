import { RouterSetupHelp } from '@/components/fleet/RouterSetupHelp'
import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { metricsApi } from '@/lib/api'
import { useAuth, isSuperAdmin, isTenantAdmin } from '@/lib/auth'
import { formatDateTime } from '@/lib/utils'
import { telemetryApi, type SourceHealth, type Unmatched } from '@/lib/telemetryApi'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DevicePicker } from '@/components/ui/device-picker'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

const names = { syslog: 'Syslog', trap: 'SNMP traps', flow: 'Traffic flows' }
// Local listeners a super admin can assign a sender on.
const listeners = ['syslog', 'trap', 'netflow', 'sflow']
const states = {
  not_configured: ['Not configured', 'text-text-secondary'],
  listening: ['Listening', 'text-warning'],
  receiving: ['Receiving', 'text-success'],
}
const input = 'block w-full rounded-[var(--radius-control)] border border-border-default bg-panel px-3 py-2 mt-1'
const SHOWN = 50
// Shown before anyone asks for more.
const FEW = 5
const size = (n: number) =>
  n >= 2 ** 30 ? (n / 2 ** 30).toFixed(1) + ' GiB' : (n / 2 ** 20).toFixed(1) + ' MiB'
type Sender = Unmatched['items'][number]
type Bound = Unmatched['bindings'][number]
type Edit =
  | { kind: 'retention'; source: SourceHealth }
  | { kind: 'assign'; sender: Sender }
  | { kind: 'remove'; bound: Bound }

/** Log and trap receipt for one organization. Renders nothing while the collector is off. */
export function TelemetrySources({ tenant }: { tenant: string }) {
  const { user } = useAuth()
  const root = isSuperAdmin(user)
  const [edit, setEdit] = useState<Edit>()
  const health = useQuery({
    queryKey: ['telemetry-sources', tenant],
    queryFn: () => telemetryApi.sources(tenant),
    // A disabled collector is asked once, not polled.
    refetchInterval: (q) => (q.state.data?.collector_enabled ? 30000 : false),
  })
  const data = health.data?.collector_enabled ? health.data : undefined
  const on = !!data
  const senders = useQuery({
    queryKey: ['telemetry-unmatched', tenant],
    queryFn: () => telemetryApi.unmatched(tenant),
    enabled: root && on,
    refetchInterval: 30000,
  })
  const bound = senders.data?.bindings.filter((b) => b.tenant_id === tenant) ?? []
  const [term, setTerm] = useState('')
  const [allSenders, setAllSenders] = useState(false)
  const fleet = useQuery({
    queryKey: ['agent-inventory', tenant],
    queryFn: () => metricsApi.inventory(tenant),
    enabled: edit?.kind === 'assign' || bound.length > 0,
  })
  const hosts = useMemo(() => new Map(fleet.data?.map((d) => [d.id, d.hostname])), [fleet.data])
  const unmatched = senders.data?.items ?? []
  const has = (...text: string[]) => text.join(' ').toLowerCase().includes(term.trim().toLowerCase())
  // A long list waits until someone looks for a sender. Those to assign come first.
  const asked = allSenders || !!term.trim()
  const open = asked || bound.length <= FEW
  const strangers = unmatched.filter((u) => has(u.address, u.listener))
  const known = bound.filter((b) => has(b.address, b.listener, hosts.get(b.device_id) ?? ''))
  if (!data)
    // Unread is not the same as off. A collector that is off draws nothing.
    return health.isError && !health.data ? (
      <p role="alert" className="text-warning">
        Log, trap and flow status could not be read. Reload to try again.
      </p>
    ) : null
  const seen = data.collector_seen
  const quiet = !seen || health.dataUpdatedAt - Date.parse(seen) > 120000
  const assigned = data.items.some((s) => s.bindings > 0)
  return (
    <section aria-labelledby="telemetry-sources" className="mt-10 space-y-3 text-sm">
      <h2 id="telemetry-sources" className="text-base font-semibold">Logs, traps and flows</h2>
      {health.isError && (
        <p role="alert" className="text-warning">
          Could not refresh. Showing what TOD reported at {formatDateTime(health.dataUpdatedAt)}.
        </p>
      )}
      {assigned && quiet && (
        <p role="alert" className="text-warning">
          No collector report since {seen ? formatDateTime(seen) : 'it was enabled'}.
        </p>
      )}
      <div className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
        {data.items.map((s) => (
          <article key={s.source} className="grid min-w-0 items-center gap-x-6 gap-y-2 px-6 py-3.5 md:grid-cols-[1fr_1fr_1.4fr_auto]">
            <div>
              <h3 id={'telemetry-' + s.source} className="font-medium">{names[s.source]}</h3>
              <p className="text-text-secondary">
                {s.bindings} assigned {s.bindings === 1 ? 'sender' : 'senders'}
              </p>
            </div>
            <div>
              <span className={states[s.state][1]}>{states[s.state][0]}</span>
              <p className="tabular-nums text-text-secondary">
                {s.last_event ? (s.source === 'flow' ? 'Last export ' : 'Last event ') + formatDateTime(s.last_event) : 'Nothing received yet'}
              </p>
            </div>
            <div className="tabular-nums text-text-secondary">
              <p>
                {s.events_today.toLocaleString('en-US')} {s.source === 'flow' ? 'rows ' : ''}today · {s.events_yesterday.toLocaleString('en-US')} yesterday (UTC)
                {s.dropped_24h > 0 && (
                  <span className="text-warning"> · {s.dropped_24h.toLocaleString('en-US')} dropped in 24 hours</span>
                )}
              </p>
              <p>
                {size(s.storage_bytes)} of {size(s.storage_limit)} · kept {s.retention_days} days
              </p>
            </div>
            {isTenantAdmin(user) && (
              <Button
                size="sm"
                variant="secondary"
                aria-describedby={'telemetry-' + s.source}
                onClick={() => setEdit({ kind: 'retention', source: s })}
              >
                Retention
              </Button>
            )}
          </article>
        ))}
      </div>
      <p className="text-text-secondary">
        Dropped counts cover what TOD received and discarded. UDP packets lost on the network before they reach TOD
        cannot be counted.
      </p>
      {root && senders.isError && (
        <p role="alert" className="text-warning">
          Senders could not be read.{' '}
          <Button size="sm" variant="secondary" onClick={() => void senders.refetch()}>Try again</Button>
        </p>
      )}
      {root && unmatched.length + bound.length > 0 && (
        <div className="!mt-6">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-semibold">Senders on the local listener</h3>
            {unmatched.length + bound.length > 10 && (
              <Input type="search" aria-label="Find a sender" placeholder="Address or device" className="max-w-64"
                value={term} onChange={(e) => setTerm(e.target.value)} />
            )}
          </div>
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {strangers.slice(0, asked ? SHOWN : FEW).map((u) => (
              <li key={u.address + u.listener + u.reason} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-6 py-3">
                <span className="tabular-nums">{u.address}</span>
                <span className="min-w-0 flex-1 text-text-secondary">
                  {u.listener}, {u.count.toLocaleString('en-US')} packets, last {formatDateTime(u.last_seen)}
                </span>
                {listeners.includes(u.listener) && (
                  <Button size="sm" variant="secondary" aria-label={'Assign ' + u.address} onClick={() => setEdit({ kind: 'assign', sender: u })}>
                    Assign
                  </Button>
                )}
              </li>
            ))}
            {open && known.slice(0, SHOWN).map((b) => (
              <li key={b.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-6 py-3">
                <span className="tabular-nums">{b.address}</span>
                <span className="min-w-0 flex-1 text-text-secondary [overflow-wrap:anywhere]">
                  {b.listener}, assigned to {hosts.get(b.device_id) ?? b.device_id}
                </span>
                <Button size="sm" variant="ghost" aria-label={'Remove ' + b.address + ' ' + b.listener} onClick={() => setEdit({ kind: 'remove', bound: b })}>
                  Remove
                </Button>
              </li>
            ))}
            {!strangers.length && !(open && known.length) && <li className="px-6 py-3 text-text-secondary">{open ? 'No sender matches.' : 'Every sender is assigned.'}</li>}
          </ul>
          {!asked && (!open || strangers.length > FEW) && (
            <Button size="sm" variant="ghost" className="mt-2" onClick={() => setAllSenders(true)}>
              {strangers.length > FEW ? `Show all ${strangers.length + bound.length} senders` : `Show ${bound.length} assigned senders`}
            </Button>
          )}
          {asked && (strangers.length > SHOWN || known.length > SHOWN) && (
            <p className="mt-3 text-text-muted">
              Showing {Math.min(strangers.length, SHOWN) + Math.min(known.length, SHOWN)} of {strangers.length + known.length}. Type part of an address or name to find the others.
            </p>
          )}
        </div>
      )}
      {edit && (
        <Change
          edit={edit}
          tenant={tenant}
          devices={fleet.data}
          organization={fleet.data?.find((d) => d.tenant_id === tenant)?.tenant_name}
          reload={fleet.isError ? () => void fleet.refetch() : undefined}
          close={() => setEdit(undefined)}
        />
      )}
      <RouterSetupHelp />
    </section>
  )
}

function Change({
  edit,
  tenant,
  devices,
  organization,
  reload,
  close,
}: {
  edit: Edit
  tenant: string
  devices?: { id: string; hostname: string; ip_address: string }[]
  /** The name of `tenant`, once a device of it is known. A sender can only be assigned to a device. */
  organization?: string
  /** Present when the device list failed to load. */
  reload?: () => void
  close: () => void
}) {
  const client = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [loss, setLoss] = useState<{ rows: number; before: string }>()
  const title = { retention: 'Retention', assign: 'Assign sender', remove: 'Remove assignment' }[edit.kind]
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && close()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {edit.kind === 'retention'
              ? names[edit.source.source]
              : edit.kind === 'assign'
                ? edit.sender.address + ' on the ' + edit.sender.listener + ' listener'
                : edit.bound.address + ' on the ' + edit.bound.listener + ' listener'}
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4 text-sm"
          onSubmit={async (e) => {
            e.preventDefault()
            const data = new FormData(e.currentTarget)
            setBusy(true)
            setError('')
            try {
              if (edit.kind === 'retention')
                await telemetryApi.retain(tenant, edit.source.source, Number(data.get('days')), !!loss)
              else if (edit.kind === 'assign')
                await telemetryApi.bind({
                  tenant_id: tenant,
                  device_id: String(data.get('device')),
                  listener: edit.sender.listener,
                  address: edit.sender.address,
                })
              else await telemetryApi.unbind(edit.bound.id)
              void client.invalidateQueries({ queryKey: ['telemetry-sources', tenant] })
              void client.invalidateQueries({ queryKey: ['telemetry-unmatched'] })
              close()
            } catch (err) {
              const response = (err as { response?: { data?: { detail?: unknown } } }).response
              const detail = response?.data?.detail
              if (detail && typeof detail === 'object' && 'rows' in detail)
                setLoss(detail as { rows: number; before: string })
              else if (!response) setError('TOD did not answer. The change may not have been saved. Try again.')
              else setError(typeof detail === 'string' ? detail : 'Unable to save. Check the fields and try again.')
            } finally {
              setBusy(false)
            }
          }}
        >
          {edit.kind === 'retention' ? (
            <label className="block">
              Days to keep {edit.source.source === 'flow' ? 'flows' : edit.source.source + ' events'}
              <input
                className={input}
                name="days"
                type="number"
                required
                min={1}
                max={90}
                defaultValue={edit.source.retention_days}
                onChange={() => setLoss(undefined)}
              />
            </label>
          ) : edit.kind === 'assign' ? (
            <>
              <p>
                Everything this address sends to the {edit.sender.listener} listener will belong to{' '}
                {organization ?? 'this organization'}. An address cannot prove who sent a packet, so assign only senders on a network you control.
              </p>
              {edit.sender.listener === 'sflow' && (
                <p>sFlow is decoded to the specification and was not checked against a real device.</p>
              )}
              <div>
                <label htmlFor="sender-device">Device</label>
                <DevicePicker id="sender-device" className="mt-1" name="device" required devices={devices} address={edit.sender.address} />
              </div>
              {reload ? (
                <p role="alert" className="flex flex-wrap items-center gap-3">
                  Devices could not be loaded.
                  <Button type="button" size="sm" variant="secondary" onClick={reload}>
                    Load devices again
                  </Button>
                </p>
              ) : (
                !devices && <p role="status">Loading devices…</p>
              )}
            </>
          ) : (
            <p>New packets from this address will no longer be stored. Events already stored remain.</p>
          )}
          {loss && (
            <p role="alert">
              This deletes about {loss.rows.toLocaleString('en-US')} stored events received before {loss.before}. It
              cannot be undone.
            </p>
          )}
          {error && <p role="alert" className="text-error">{error}</p>}
          <Button disabled={busy} variant={loss ? 'destructive' : 'default'}>
            {busy
              ? 'Saving…'
              : loss
                ? 'Delete and save'
                : edit.kind === 'retention'
                  ? 'Save'
                  : edit.kind === 'assign' && organization
                    ? 'Assign to ' + organization
                    : title}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  )
}
