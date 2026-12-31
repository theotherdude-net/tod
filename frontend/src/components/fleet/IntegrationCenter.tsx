import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { api, metricsApi } from '@/lib/api'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { counted, formatDateTime } from '@/lib/utils'
import { IntegrationPreview } from './IntegrationPreview'
import { ProxmoxResources } from './ProxmoxResources'
import { ProxmoxSetup } from './ProxmoxSetup'
import { RemotePollerDialog, type Agent, type Edit } from './RemotePollerDialog'
import { TelemetrySources } from './TelemetrySources'

type Source = {
  provider?: string
  id: string
  label: string
  count: number | null
  gaps: number | null
  last_sync: string | null
  error?: string
  managed?: boolean
  monitor?: boolean
  mode?: string
}

const when = (date: string | null) => (date ? formatDateTime(date) : 'never')
// Fixed columns, so rows with different buttons still line up.
const row = 'grid items-center gap-x-6 gap-y-2 px-6 py-3.5 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_11rem_10rem_27rem]'
const list = 'divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel'

export function IntegrationCenter() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  const allowed = isTenantAdmin(user)
  return (
    <>
      <PageHeader>Connected services</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!allowed ? 'An organization administrator can see and change connected services.'
          : tenant ? 'Where TOD gets devices and readings from.'
            : 'Select an organization in the header to manage connected services.'}
      </p>
      {allowed && tenant && <Center key={tenant} tenant={tenant} />}
    </>
  )
}

/** A failed read, above whatever was read before it. */
function NotRead({ query, what }: { query: { error: unknown; refetch: () => unknown }; what: string }) {
  return (
    <p role="alert" className="mb-3">
      {getErrorMessage(query.error, `The ${what} did not load.`)}{' '}
      <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
    </p>
  )
}

/** The state of a connection in a word, and its color. */
function stateOf(s: Source, now: number): [string, string] {
  if (s.error) return ['Sync failed', 'text-error']
  if (s.monitor === false) return ['Monitoring off', 'text-text-secondary']
  if (s.count === 0) return ['No devices', 'text-warning']
  if (!s.last_sync) return ['Awaiting sync', 'text-warning']
  if (now - Date.parse(s.last_sync) > 600000) return ['Stale', 'text-warning']
  return s.gaps ? ['Partial', 'text-warning'] : ['Current', 'text-success']
}

function Connection({ s, now, tenant }: { s: Source; now: number; tenant: string }) {
  const { user } = useAuth()
  const base = '/api/tenants/' + tenant
  const [state, color] = stateOf(s, now)
  const proxmox = s.provider === 'proxmox'
  const things = s.count == null
    ? (proxmox ? 'resources not known' : 'devices not known')
    : proxmox ? counted(s.count, 'resource', 'resources') : counted(s.count, 'device', 'devices')
  return (
    <li className={row}>
      <div className="min-w-0 [overflow-wrap:anywhere]">
        <p className="font-medium">{s.label}</p>
        <p className="text-text-secondary">
          {!s.mode ? 'Polled by TOD itself' : proxmox ? 'Proxmox VE, read only' : 'UniFi, ' + s.mode}
        </p>
      </div>
      <div>
        <p className={color}>{state}</p>
        <p className="text-text-secondary">{things + (s.gaps ? ' · ' + s.gaps + ' with gaps' : '')}</p>
      </div>
      <p className="text-text-secondary">
        {s.mode ? 'Last sync' : 'Last contact'} <span className="block tabular-nums">{when(s.last_sync)}</span>
      </p>
      {(s.provider === 'unifi' || proxmox) && (
        <div className="flex flex-wrap gap-2 lg:justify-end">
          {s.provider === 'unifi' && <IntegrationPreview tenantId={tenant} siteId={s.id} mode="site" label="Manage site" />}
          {proxmox && s.monitor && <ProxmoxResources base={base + '/integrations/' + s.id} label={s.label} />}
          {proxmox && s.monitor && isSuperAdmin(user) && <ProxmoxSetup base={base} cluster={s.id} label={s.label} />}
          {proxmox && s.managed && isSuperAdmin(user) && <ProxmoxSetup base={base} replace={s.id} label={s.label} />}
        </div>
      )}
      {s.error && <p className="col-span-full text-error [overflow-wrap:anywhere]" role="alert">{s.error}</p>}
    </li>
  )
}

function Center({ tenant }: { tenant: string }) {
  const { user } = useAuth()
  const root = isSuperAdmin(user)
  const base = '/api/tenants/' + tenant
  const [edit, setEdit] = useState<Edit>()
  const [showPast, setShowPast] = useState(false)
  const sources = useQuery({
    queryKey: ['integration-health', tenant],
    queryFn: async () => (await api.get<Source[]>(base + '/integrations/health')).data,
    refetchInterval: 30000,
    retry: false,
  })
  const agents = useQuery({
    queryKey: ['agents', tenant],
    queryFn: async () => (await api.get<Agent[]>(base + '/agents')).data,
    refetchInterval: 15000,
    retry: false,
  })
  // Pollers set up in a file on the server. Most organizations have none, and then see no button.
  const filed = useQuery({
    queryKey: ['remote-checks', tenant],
    queryFn: async () => (await api.get<unknown[]>(base + '/remote-checks')).data,
    retry: false,
  })
  const past = (a: Agent) => a.state === 'Revoked' || a.state === 'Expired'
  const current = agents.data?.filter((a) => !past(a)) ?? []
  const history = agents.data?.filter(past) ?? []
  const fleet = useQuery({
    // Agent labels only need inventory refreshes, not each telemetry batch.
    queryKey: ['agent-inventory', tenant],
    refetchInterval: 30000,
    queryFn: () => metricsApi.inventory(tenant),
    enabled: edit?.kind === 'assign' || edit?.kind === 'enroll' ||
      current.some(agent => Object.keys(agent.targets).length > 0),
  })
  const names = useMemo(() => new Map(fleet.data?.map(d => [d.id, d.hostname])), [fleet.data])
  // Kinds of device TOD polls itself are listed once there is one.
  const connections = sources.data?.filter((s) => s.count !== 0 || !['routeros', 'snmp'].includes(s.provider ?? '')) ?? []
  return (
    <>
      {root && (
        <div className="mt-5 flex flex-wrap gap-2">
          <IntegrationPreview tenantId={tenant} label="Connect UniFi" mode="connect" />
          <ProxmoxSetup base={base} />
        </div>
      )}
      <section aria-label="Connections" className="mt-6 text-sm">
        {sources.isError && <NotRead query={sources} what="connections" />}
        {sources.isPending ? <p role="status" className="text-text-secondary">Loading connections…</p>
          : sources.data && (connections.length ? (
            <ul className={list}>
              {connections.map((s) => <Connection key={s.id} s={s} now={sources.dataUpdatedAt} tenant={tenant} />)}
            </ul>
          ) : (
            <p className="text-text-secondary">
              No services or devices yet.{!root && ' A super admin connects UniFi and Proxmox VE.'}
            </p>
          ))}
      </section>

      <TelemetrySources tenant={tenant} />

      <section className="mt-10 text-sm" aria-labelledby="remote-pollers">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="remote-pollers" className="text-base font-semibold">Remote pollers</h2>
          <div className="flex flex-wrap gap-2">
            {!!filed.data?.length && <IntegrationPreview mode="checks" label="Remote checks" tenantId={tenant} />}
            <Button variant="secondary" onClick={() => setEdit({ kind: 'enroll' })}>Enroll remote poller</Button>
          </div>
        </div>
        {agents.isError && <NotRead query={agents} what="remote pollers" />}
        {agents.isPending ? <p role="status" className="text-text-secondary">Loading remote pollers…</p>
          : agents.data && (current.length ? (
            <ul className={list}>
              {current.map((agent) => <Poller key={agent.id} agent={agent} names={names} now={agents.dataUpdatedAt} onEdit={setEdit} />)}
            </ul>
          ) : (
            <p className="text-text-secondary">None yet. A remote poller reads SNMP devices and runs checks at a site TOD cannot reach, and reports over HTTPS.</p>
          ))}
        {history.length > 0 && (
          <div className="mt-4">
            <button type="button" className="text-text-secondary hover:text-text-primary" aria-expanded={showPast}
              aria-controls="agent-history" onClick={() => setShowPast(!showPast)}>
              {showPast ? 'Hide' : 'Show'} revoked and expired remote pollers ({history.length})
            </button>
            <ul id="agent-history" hidden={!showPast} className={showPast ? 'mt-3 ' + list : ''}>
              {showPast && history.map((agent) => (
                <li key={agent.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3">
                  <span className="min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]">{agent.label}</span>
                  <span className="text-text-secondary">{agent.state}. Last contact {when(agent.last_seen)}</span>
                  {agent.state === 'Expired' && (
                    <Button size="sm" variant="ghost" aria-label={'Revoke ' + agent.label} onClick={() => setEdit({ kind: 'revoke', agent })}>Revoke</Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
      {edit && (
        <RemotePollerDialog
          edit={edit}
          agents={agents.data}
          tenant={tenant}
          devices={fleet.data}
          reload={fleet.isError ? () => void fleet.refetch() : undefined}
          close={() => setEdit(undefined)}
        />
      )}
    </>
  )
}

function Poller({ agent, names, now, onEdit }: { agent: Agent; names: Map<string, string>; now: number; onEdit: (edit: Edit) => void }) {
  const [all, setAll] = useState(false)
  const latest = new Map<string, Agent['results'][number]>()
  for (const row of agent.results) if (!latest.has(row.subject)) latest.set(row.subject, row)
  const results = [
    ...Object.keys(agent.targets).map((id) => ({ subject: 'snmp:' + id, name: names.get(id) ?? agent.targets[id] })),
    ...agent.checks.map((name) => ({ subject: 'check:' + name, name })),
  ].map(({ subject, name }) => {
    const last = latest.get(subject)
    const stale = !!last && now - Date.parse(last.observed_at) > agent.interval_seconds * 3000
    return { subject, name, last, stale, fine: last?.payload.state === 'OK' && !stale }
  })
  const trouble = results.filter((r) => !r.fine)
  const shown = all ? results : trouble.slice(0, 5)
  const active = ['Connected', 'Offline'].includes(agent.state)
  return (
    <li className="px-6 py-3.5">
      <div className="grid items-center gap-x-6 gap-y-2 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_16rem_25rem]">
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <p className="font-medium">{agent.label}</p>
          <p className="text-text-secondary">
            Every {agent.interval_seconds} seconds{agent.agent_version && `, version ${agent.agent_version}`}
            {agent.queued > 0 && `, ${agent.queued} queued`}
            {agent.dropped > 0 && <span className="text-warning">, {agent.dropped} dropped</span>}
          </p>
        </div>
        <div>
          <p className={agent.state === 'Connected' ? 'text-success' : agent.state === 'Offline' ? 'text-error' : 'text-warning'}>
            {agent.state === 'Pending' ? 'Waiting to be paired' : agent.state}
          </p>
          <p className="text-text-secondary">Last contact {when(agent.last_seen)}</p>
        </div>
        <div className="flex flex-wrap gap-2 lg:justify-end">
          {active && (
            <>
              <Button size="sm" variant="secondary" aria-label={'Assignments of ' + agent.label} onClick={() => onEdit({ kind: 'assign', agent })}>Assignments</Button>
              <Button size="sm" variant="secondary" aria-label={'Add remote device to ' + agent.label} onClick={() => onEdit({ kind: 'add', agent })}>Add remote device</Button>
            </>
          )}
          <Button size="sm" variant="ghost" aria-label={'Revoke ' + agent.label} onClick={() => onEdit({ kind: 'revoke', agent })}>Revoke</Button>
        </div>
      </div>
      {!!agent.invalid && (
        <p role="alert" className="mt-2 text-warning">
          {counted(agent.invalid, 'assigned device has', 'assigned devices have')} changed address or been removed, and {agent.invalid === 1 ? 'is' : 'are'} not polled. Review the assignments.
        </p>
      )}
      {shown.length > 0 && (
        <ul className="mt-3 divide-y divide-border-subtle border-t border-border-subtle">
          {shown.map(({ subject, name, last, stale, fine }) => (
            <li key={subject} className="flex flex-wrap gap-x-6 gap-y-1 py-2">
              <span className="min-w-0 flex-1 basis-40 [overflow-wrap:anywhere]">
                {name}
                {last?.payload.output && <span className="block text-text-secondary">{last.payload.output}</span>}
              </span>
              <span className={fine ? 'text-text-secondary' : 'text-warning'}>{last ? (stale ? 'Stale, was ' : '') + last.payload.state : 'No result yet'}</span>
              {last && <span className="tabular-nums text-text-muted">{when(last.observed_at)}</span>}
            </li>
          ))}
        </ul>
      )}
      {results.length > (all ? 0 : shown.length) && (
        <Button size="sm" variant="ghost" className="-ml-3 mt-2" aria-expanded={all} onClick={() => setAll(!all)}
          aria-label={all ? 'Show fewer results of ' + agent.label : `Show all ${counted(results.length, 'result', 'results')} of ${agent.label}`}>
          {all ? 'Show fewer' : `Show all ${counted(results.length, 'result', 'results')}`}
        </Button>
      )}
    </li>
  )
}
