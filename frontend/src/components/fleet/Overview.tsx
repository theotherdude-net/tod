import { relativeTime } from '@/lib/utils'
import { NativeSelect } from '@/components/ui/native-select'
import { Link } from '@tanstack/react-router'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { api } from '@/lib/api'
import { EventsTimeline } from '@/components/dashboard/EventsTimeline'
import { alertsApi, type AlertEvent } from '@/lib/alertsApi'
import { canWrite, useAuth } from '@/lib/auth'
import { ProxmoxHistory } from './ProxmoxResources'
import { AttentionList } from './AttentionList'
import { Connect } from './Connect'
import { LastDay } from './LastDay'
import { connectable, family, needsReview } from './fleetIndex'
import { notPolledYet } from './firstPoll'
import { Freshness, Glyph, Node, Related, Status, Traffic } from './WorkspaceParts'
import { pct, stamp, uptime, useSearchTerm, type Scope } from './workspaceShared'

function IncidentActions({event}: {event:AlertEvent}) {
  const {user} = useAuth()
  const client = useQueryClient()
  const action = useMutation({
    mutationFn: async (kind:'acknowledge'|'silence') => {
      if (kind === 'acknowledge') await alertsApi.acknowledgeAlert(event.tenant_id,event.id)
      else await alertsApi.silenceAlert(event.tenant_id,event.id,60)
    },
    onSuccess: () => {
      for(const key of ['alerts','workspace-active','alert-active-count','device-alerts'])
        void client.invalidateQueries({queryKey:[key]})
    },
  })
  if(event.status !== 'firing') return null
  const silenced = event.silenced_until && new Date(event.silenced_until) > new Date()
  return <div className="ws-links">
    {event.acknowledged_at ? <span>Acknowledged {event.acknowledged_by_name} · {stamp(event.acknowledged_at)}</span> :
      canWrite(user) && <button disabled={action.isPending} onClick={()=>action.mutate('acknowledge')}>Acknowledge</button>}
    {silenced ? <span>Silenced until {stamp(event.silenced_until)}</span> :
      canWrite(user) && <button disabled={action.isPending} onClick={()=>action.mutate('silence')}>Silence 1 hour</button>}
    {action.isError && <span role="alert">Could not update alert. Try again.</span>}
  </div>
}

/** How long ago, with the exact time for whoever needs it. */
const When = ({ at }: { at?: string | null }) =>
  <time dateTime={at ?? undefined} title={stamp(at ?? null)}>{relativeTime(at)}</time>

function EventRow({ event: e }: { event: AlertEvent }) {
  return (
    <details className="ws-event">
      <summary>
        <span aria-hidden className={'ws-dot ' + (e.status === 'resolved' ? 'done' : e.severity)} />
        <b>
          {e.device_hostname || 'Device'} ·{' '}
          {e.rule_name ||
            (e.metric?.includes(':snmp:')
              ? 'SNMP'
              : e.metric?.startsWith('agent:')
                ? 'Remote poller'
                : e.metric?.replaceAll('_', ' ') || 'Alert')}
        </b>
        <span className="capitalize">{e.status === 'resolved' ? 'Resolved' : e.severity}</span>
        <When at={e.status === 'resolved' ? e.resolved_at : e.fired_at} />
        <ChevronRight size={16} />
      </summary>
      <p>{e.message}</p>
      <IncidentActions event={e} />
      <p>Began {stamp(e.fired_at)}{e.resolved_at && ', resolved ' + stamp(e.resolved_at)}</p>
      <div className="ws-links">
        <Link to="/devices" search={{ device: e.device_id }}>
          Open device
        </Link>
        <Link to="/topology" search={{ device: e.device_id }}>
          View dependencies
        </Link>
        <Link to="/alerts" search={{device_id:e.device_id}}>Manage alerts</Link>
      </div>
    </details>
  )
}
export function Overview({
  index,
  tenant,
  updated,
  options,
  change,
  active,
}: Scope & {
  updated: number
  active: import('@tanstack/react-query').UseQueryResult<
    Awaited<ReturnType<typeof alertsApi.getAlerts>>
  >
}) {
  const { user } = useAuth()
  const recent = useQuery({
    queryKey: ['workspace-recent', tenant],
    enabled: !!tenant,
    queryFn: () => alertsApi.getAlerts(tenant!, { status: 'resolved', per_page: 3 }),
    refetchInterval: 30000,
  })
  const clients = useQuery({
    queryKey: ['wireless-counts', tenant],
    enabled: !!tenant,
    queryFn: async () =>
      (
        await api.get<{
          native: number | null
          sites: { wireless: number; unavailable?: boolean }[]
        }>('/api/tenants/' + tenant + '/fleet/wireless-counts')
      ).data,
    refetchInterval: 30000,
  })
  const counts = clients.data
  const wireless =
    clients.isSuccess &&
    counts &&
    (counts.native != null || counts.sites.length) &&
    !counts.sites.some((s) => s.unavailable)
      ? counts.sites.reduce((sum, s) => sum + s.wireless, counts.native ?? 0)
      : null
  const n = index.total,
    bad = index.issues,
    online = index.online ?? n - bad
  const firing = active.isSuccess ? active.data.total : null
  const selected = index.current
  const root = index.parent ?? selected
  const first = active.isSuccess
    ? active.data.items.find((e) => e.device_id === selected?.id && !e.acknowledged_at)
    : undefined
  const others = active.data?.items.filter((e) => e.id !== first?.id) ?? []
  const stale = index.stale ?? 0
  const headline = first && !first.acknowledged_at
    ? (first.device_hostname || (selected?.id === first.device_id ? selected.hostname : 'Device')) +
      ' · ' +
      (first.rule_name || (first.metric?.startsWith('agent:') ? 'Remote poller' : first.metric?.replaceAll('_', ' ')) || 'Active alert')
    : !first && selected && needsReview(selected)
      ? selected.hostname +
        (notPolledYet(selected)
          ? ' · Not polled yet'
          : selected.stale
            ? ' · Last contact overdue'
            : ' · ' + selected.status)
      : null
  const [chartFilter, setChartFilter] = useSearchTerm(options.term ?? '', (term) =>
    change({ term }),
  )
  const attention = index.attention
  const grouped = tenant && attention && (attention.items.length > 0 || attention.backup)
  const [sample, ...candidates] = index.items
  const alerts = (headline || (!!firing && others.length > 0)) && (
    <section className="ws-attention" aria-label={grouped ? 'Device alerts' : 'Needs attention'}>
      {headline && (
        <div className="ws-incident">
          <span
            aria-hidden
            className={'ws-dot ' + (first && first.severity !== 'critical' ? 'warning' : first || selected?.status === 'offline' ? 'critical' : 'warning')}
          />
          <div>
            <h2>{headline}</h2>
            {first && <p>{first.message}</p>}
            {first && <IncidentActions key={first.id} event={first} />}
            {!first && selected && needsReview(selected) && notPolledYet(selected) && canWrite(user) && (
              <Link
                to="/tenants/$tenantId/devices/add"
                params={{ tenantId: selected.tenant_id }}
                search={{ device: selected.id }}
              >
                What was tested when it was added
              </Link>
            )}
          </div>
          {first ? (
            <span className="ws-when">
              <span className="capitalize">{first.severity}</span>
              <When at={first.fired_at} />
            </span>
          ) : (
            <span className="ws-when"><span>Last contact <When at={selected?.last_seen} /></span></span>
          )}
        </div>
      )}
      {!!firing && others.map((e) => <EventRow key={e.id} event={e} />)}
      {!!firing && others.length > 0 && <Link className="ws-all" to="/alerts">All active alerts ({firing})</Link>}
    </section>
  )
  return (
    <>
      <header className="ws-lead">
        <h1>
          {online === n ? (n === 1 ? 'Your device is online' : `All ${n} devices are online`)
            : `${online} of ${n} devices are online`}
        </h1>
        <div className="ws-links ws-summary">
          {!tenant ? (
            <span>Choose an organization to see its alerts</span>
          ) : active.isError ? (
            <span role="alert">
              Alert status unavailable. <button onClick={() => active.refetch()}>Retry</button>
            </span>
          ) : firing == null ? (
            <span>Checking alerts…</span>
          ) : (
            <Link to="/alerts">
              {firing || 'No'} active alert{firing === 1 ? '' : 's'}
            </Link>
          )}
          {!!index.maintenance && <span>{index.maintenance} in maintenance</span>}
          {!!bad && (
            <Link to="/devices" search={{ issues: true }}>
              {bad} device{bad === 1 ? ' needs' : 's need'} review
              {stale ? ' (' + stale + ' stale)' : ''}
            </Link>
          )}
          {wireless != null ? (
            <Link to="/wireless">{wireless} wireless clients</Link>
          ) : (
            tenant && !clients.isPending && <Link to="/wireless">Wireless count unavailable</Link>
          )}
        </div>
      </header>
      {grouped && <AttentionList tenant={tenant} attention={attention} />}
      {grouped && alerts && firing ? (
        <details className="ws-individual">
          <summary>Individual alerts</summary>
          {alerts}
        </details>
      ) : alerts}
      <div className="ws-investigation">
        <section className="ws-branch">
          {index.missing && !selected && (
            <p role="alert">Device unavailable in this organization.</p>
          )}
          {root && selected && (
            <>
              <div className="ws-line">
                <h2>{root.site_name || 'Network relationships'}</h2>
                <Link to="/topology" search={{ device: selected.id }}>
                  Topology
                </Link>
              </div>
              <Node destination="/" d={root} selected={selected.id} org={!tenant} />
              <Related
                destination="/"
                list={index.related}
                selected={selected.id}
                org={!tenant}
                change={(n) => change({ children: { [root.id]: n } })}
              />
              <p>
                {index.related.total
                  ? (index.downstream_online ?? index.related.total - (index.downstream_issues ?? 0)) +
                    ' of ' +
                    index.related.total +
                    ' downstream devices reporting online'
                  : 'No recorded downstream links'}
              </p>
            </>
          )}
        </section>
        <section id="branch-inspector" className="ws-inspector">
          {selected && (
            <div className="ws-line ws-device">
              <div>
                <h2>{selected.hostname}</h2>
                <p><Status d={selected} />{!tenant && <span className="ml-3">{selected.tenant_name}</span>}</p>
              </div>
              <div className="ws-acts">
                {connectable(selected, canWrite(user)) && (
                  <Connect tenantId={selected.tenant_id} deviceId={selected.id} deviceName={selected.hostname} key={selected.id} />
                )}
                <Link className="ws-button" to="/tenants/$tenantId/devices/$deviceId"
                  params={{ tenantId: selected.tenant_id, deviceId: selected.id }}>
                  Open device
                </Link>
              </div>
            </div>
          )}
          {selected?.device_type === 'proxmox' && !options.focus ? (
            <ProxmoxHistory
              url={
                '/api/tenants/' + selected.tenant_id + '/integrations/proxmox/device/' + selected.id
              }
            />
          ) : sample ? (
            <>
              <Traffic
                d={sample}
                compact
                key={sample.id}
                context={
                  index.candidates > 1
                    ? sample.id === index.parent?.id
                      ? 'Upstream traffic'
                      : sample.id === selected?.id
                        ? 'Device traffic'
                        : 'Selected device traffic'
                    : undefined
                }
              />
              {index.candidates > 1 && (
                <details className="ws-pick">
                  <summary>Chart another device</summary>
                  <div className="ws-controls">
                  {index.candidates > 25 && (
                    <input
                      type="search"
                      placeholder="Find chart device"
                      aria-label="Find chart device"
                      value={chartFilter}
                      onChange={(e) => setChartFilter(e.target.value)}
                    />
                  )}
                  <NativeSelect
                    aria-label="Chart device"
                    className="max-w-full"
                    value={sample.id}
                    onChange={(e) => change({ focus: e.target.value })}
                  >
                    <option value={sample.id}>
                      {!tenant ? sample.tenant_name + ' / ' : ''}
                      {sample.hostname}
                    </option>
                    {candidates.map((d) => (
                      <option key={d.id} value={d.id}>
                        {!tenant ? d.tenant_name + ' / ' : ''}
                        {d.hostname}
                      </option>
                    ))}
                  </NativeSelect>
                  </div>
                </details>
              )}
            </>
          ) : (
            <p>No chart device available.</p>
          )}
          {selected && (
            <dl className="ws-details">
              {[
                ['Address', selected.ip_address || '—'],
                ['Kind', selected.model || family(selected)],
                ['Processor', pct(selected.last_cpu_load)],
                ['Memory', pct(selected.last_memory_used_pct)],
                ['Running for', uptime(selected.uptime_seconds)],
                ['Last contact', stamp(selected.last_seen)],
                ...(index.parent
                  ? [[selected.relationship || 'Upstream', index.parent.hostname]]
                  : []),
              ].map(([name, value]) => (
                <div key={name}><dt>{name}</dt><dd>{value}</dd></div>
              ))}
            </dl>
          )}
        </section>
      </div>
      {tenant && <LastDay tenant={tenant} />}
      <div className="ws-columns">
        <section className="ws-box">
          <div className="ws-line">
            <h2>Fleet</h2>
            <Link to="/devices">All devices</Link>
          </div>
          {Object.entries(index.groups).map(([g, { count, issues, example, online: reporting, maintenance }]) => {
            return (
              <Link className="ws-family" key={g} to="/devices" search={{ group: g }}>
                <Glyph d={example} />
                <div className="flex-1">
                  <h3>{g}</h3>
                  <small>
                    {count} device{count === 1 ? '' : 's'}
                  </small>
                </div>
                <span className={issues ? 'text-warning' : maintenance ? 'text-accent' : 'text-success'}>
                  ● {issues ? issues + ' to review' : maintenance ? maintenance + ' in maintenance' : (reporting ?? count) + ' online'}
                </span>
                <ChevronRight size={16} />
              </Link>
            )
          })}
          <div className="ws-links">
            <Link to="/topology">Network relationships</Link>
            <Link to="/traffic">Traffic</Link>
          </div>
        </section>
        {tenant && (
          <section className="ws-box">
            <div className="ws-line">
              <h2>Recently resolved</h2>
              <Link to="/alerts" search={{ history: true }}>
                Alert history
              </Link>
            </div>
            {recent.isError ? (
              <p>Alert history unavailable</p>
            ) : recent.isPending ? (
              <p>Loading history…</p>
            ) : recent.data.items.length ? (
              recent.data.items.map((e) => <EventRow key={e.id} event={e} />)
            ) : (
              <p>No resolved alerts</p>
            )}
          </section>
        )}
      </div>
      {tenant && <EventsTimeline tenantId={tenant} isSuperAdmin={false} />}
      <div className="ws-foot">
        <Freshness />
        <small>Snapshot {stamp(new Date(updated).toISOString())}</small>
      </div>
    </>
  )
}
