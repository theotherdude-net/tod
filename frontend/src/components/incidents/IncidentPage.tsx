import { useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { IncidentNotes } from '@/components/alerts/IncidentNotes'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { DeviceLink } from '@/components/ui/device-link'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { incidentsApi, type IncidentDetail } from '@/lib/incidentsApi'
import { counted, formatDate, formatDateTime, timeZone } from '@/lib/utils'
import { grouped, lasting, places, saidWords, stateColor, STATES } from './incidentWords'
import { Timeline, type TimelineFilters } from './Timeline'
import { timeWords, type Entry } from './timelineWords'

const SHOWN = 6

/** Where the original of an entry can be read, or null when no page holds it. */
function original(tenant: string, e: Entry): string | null {
  const device = e.device_id && `/tenants/${tenant}/devices/${e.device_id}`
  if (e.kind === 'alert' || e.kind === 'recovered') return e.device_id && `/alerts?history=true&device_id=${e.device_id}`
  if (e.kind === 'log' || e.kind === 'trap') return device && device + '?view=logs'
  if (e.kind === 'firmware') return '/firmware'
  if (e.kind === 'maintenance') return '/maintenance'
  if (e.kind === 'config_change' || e.kind === 'backup') return device
  return null
}

export function IncidentPage({ tenantId, incidentId }: { tenantId: string; incidentId: string }) {
  const found = useQuery({
    queryKey: ['incident', tenantId, incidentId],
    queryFn: () => incidentsApi.get(tenantId, incidentId),
    refetchInterval: (q) => (q.state.data?.state === 'open' ? 30000 : false),
    retry: false,
  })
  const back = <Link to="/incidents" className="text-sm text-accent hover:underline">All incidents</Link>
  if (found.data) return <>{back}<Page tenant={tenantId} incident={found.data} stale={found.isError} /></>
  const gone = found.error instanceof AxiosError && found.error.response?.status === 404
  return (
    <>
      {back}
      {!found.error ? <p role="status" className="mt-4 text-text-secondary">Loading the incident…</p>
        : gone ? <p className="mt-4">This incident doesn’t exist, or belongs to another organization.</p> : (
          <p role="alert" className="mt-4">
            {getErrorMessage(found.error, 'The incident did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void found.refetch()}>Try again</Button>
          </p>
        )}
    </>
  )
}

function Answer({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-lg border border-border bg-panel px-6 py-5 text-sm">
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      {children}
    </section>
  )
}

function Page({ tenant, incident: i, stale }: { tenant: string; incident: IncidentDetail; stale: boolean }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const [all, setAll] = useState(false)
  const act = useMutation({
    mutationFn: (action: 'acknowledge' | 'close') => incidentsApi.act(tenant, i.id, action),
    onSettled: () => {
      for (const key of ['incident', 'incidents', 'alerts', 'alert-active-count']) void client.invalidateQueries({ queryKey: [key] })
    },
    onError: (error) => toast({ title: 'Nothing was changed', description: getErrorMessage(error), variant: 'destructive' }),
  })
  const close = async () => {
    const still = i.firing ? ` ${counted(i.firing, 'alert is', 'alerts are')} still firing and will stay on the Alerts page.` : ''
    if (await confirmAction('Close this incident?' + still, undefined, 'Close incident')) act.mutate('close')
  }
  const members = all ? i.members : i.members.slice(0, SHOWN)
  const device = i.members[0]?.id
  const changes = grouped(i.changes)
  return (
    <>
      <div className="device-head mb-6 mt-2">
        <div>
          <PageHeader>{i.title}</PageHeader>
          <div className="device-facts">
            <span className={stateColor(i)}>{STATES[i.state]}</span>
            <span>Started {formatDateTime(i.opened_at)}</span>
            <span>{lasting(i, new Date().toISOString())}</span>
            {i.state === 'closed' && i.firing > 0 && <span className="text-warning">{counted(i.firing, 'alert', 'alerts')} still firing</span>}
          </div>
          {stale && <p role="alert" className="mt-2 text-sm text-warning">Could not refresh. This is what TOD last sent.</p>}
        </div>
        {canWrite(user) && (
          <div className="device-acts">
            {i.waiting > 0 && (
              <Button disabled={act.isPending} onClick={() => act.mutate('acknowledge')}>Acknowledge {counted(i.waiting, 'alert', 'alerts')}</Button>
            )}
            {i.state !== 'closed' && <Button variant="secondary" disabled={act.isPending} onClick={() => void close()}>Close incident</Button>}
          </div>
        )}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Answer title="What happened">
          <ul className="space-y-1">
            {i.said.map((line) => <li key={line.what} className="[overflow-wrap:anywhere]">{saidWords(line, timeZone)}</li>)}
          </ul>
        </Answer>
        <Answer title="Who is affected">
          <p className="mb-2">{places(i.devices, i.sites)}</p>
          <ul className="space-y-1">
            {members.map((m) => (
              <li key={m.id} className="flex flex-wrap gap-x-3">
                <DeviceLink tenantId={tenant} deviceId={m.id}>{m.hostname ?? 'A removed device'}</DeviceLink>
                <span className={m.status === 'offline' ? 'text-error' : m.status === 'online' ? 'text-success' : 'text-text-muted'}>
                  {m.status === 'offline' ? 'Offline now' : m.status === 'online' ? 'Online now' : 'Not known now'}
                </span>
              </li>
            ))}
          </ul>
          {!all && i.members.length > SHOWN && (
            <Button size="sm" variant="ghost" className="mt-2" onClick={() => setAll(true)}>Show {i.members.length - SHOWN} more</Button>
          )}
          {all && i.devices > i.members.length && <p className="mt-2 text-text-muted">Showing {i.members.length} of {i.devices.toLocaleString('en-US')}.</p>}
        </Answer>
        <Answer title="What changed">
          {!changes.length ? (
            <p className="text-text-secondary">No recorded change in the day before, on these devices or the ones they are reached through.</p>
          ) : (
            <ul className="space-y-2">
              {changes.slice(0, SHOWN).map(({ entry: c, hostnames }, n) => {
                const at = timeWords(c.at, timeZone), href = original(tenant, c)
                return (
                  <li key={n} className="[overflow-wrap:anywhere]">
                    <span className="block text-text-secondary">
                      <time dateTime={c.at} title={at.utc}>{formatDateTime(c.at)}</time>{hostnames.length > 0 && ` · ${hostnames.length === 1 ? hostnames[0] : `${hostnames[0]} and ${counted(hostnames.length - 1, 'other device', 'other devices')}`}`}
                    </span>
                    {href ? <Link to={href} className="text-accent hover:underline">{c.title}</Link> : c.title}
                  </li>
                )
              })}
            </ul>
          )}
          {changes.length > SHOWN && <p className="mt-2 text-text-muted">{counted(changes.length - SHOWN, 'earlier change is', 'earlier changes are')} not shown here.</p>}
        </Answer>
        <Answer title="What helped before">
          {!i.helped.length ? (
            <p className="text-text-secondary">No saved fix for this kind of incident. When it recovers, write what fixed it below, mark it verified and share it.</p>
          ) : (
            <>
              <ul className="space-y-3">
                {i.helped.map((h) => (
                  <li key={h.id} className="[overflow-wrap:anywhere]">
                    “{h.text}”
                    <span className="block text-text-secondary">
                      {formatDate(h.at)}, on {h.same_device ? 'the same device' : h.hostname ?? 'a removed device'}{' '}
                      <Link to="/tenants/$tenantId/incidents/$incidentId" params={{ tenantId: tenant, incidentId: h.incident_id }} className="text-accent hover:underline">
                        Open that incident
                      </Link>
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-text-muted">A lead, not a cause. Check that this is the same fault first.</p>
            </>
          )}
        </Answer>
      </div>

      {i.note_alert && device && (
        <div className="mt-4">
          <IncidentNotes alert={{
            id: i.fix_alert ?? i.note_alert, tenant_id: tenant, device_id: device, resolved_at: i.fix_alert ? i.ended_at ?? i.opened_at : null,
          }} />
        </div>
      )}
      <Recorded tenant={tenant} id={i.id} open={i.state === 'open'} />
    </>
  )
}

function Recorded({ tenant, id, open }: { tenant: string; id: string; open: boolean }) {
  const navigate = useNavigate()
  const [filters, setFilters] = useState<TimelineFilters>({ kinds: [], device: null })
  const found = useQuery({
    queryKey: ['incident', tenant, id, 'timeline'],
    queryFn: () => incidentsApi.timeline(tenant, id),
    refetchInterval: open ? 60000 : false,
    retry: false,
  })
  const data = found.data
  const kinds = useMemo(() => [...new Set(data?.entries.map((e) => e.kind))], [data])
  const entries = useMemo(() => (data?.entries ?? []).filter((e) =>
    (!filters.kinds.length || filters.kinds.includes(e.kind)) && (!filters.device || e.device_id === filters.device)), [data, filters])
  return (
    <section className="mt-8" aria-labelledby="incident-timeline">
      <h2 id="incident-timeline" className="mb-3 text-base font-semibold">Timeline</h2>
      {!data ? (
        found.isError ? (
          <p role="alert" className="text-sm">
            {getErrorMessage(found.error, 'The timeline did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void found.refetch()}>Try again</Button>
          </p>
        ) : <p role="status" className="text-sm text-text-secondary">Loading the timeline…</p>
      ) : (
        <div className="rounded-lg border border-border bg-panel px-6 py-5">
          <Timeline
            entries={entries} zone={timeZone} link={(e) => original(tenant, e)} kinds={kinds} devices={data.devices}
            filters={filters} onFilters={setFilters} truncated={data.truncated} devicesLeftOut={data.devices_left_out}
            onOpen={(e) => { const to = original(tenant, e); if (to) void navigate({ to }) }}
          />
        </div>
      )}
    </section>
  )
}
