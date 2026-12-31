import { NativeSelect } from '@/components/ui/native-select'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useShortcut } from '@/hooks/useShortcut'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { metricsApi, type FleetDevice as Device } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { alertsApi } from '@/lib/alertsApi'
import { useFleetSelection } from '@/hooks/useFleetSelection'
import { canWrite, useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { DeviceLink } from '@/components/ui/device-link'
import { ProxmoxHistory } from './ProxmoxResources'
import { Connect } from './Connect'
import { connectable, family, needsReview } from './fleetIndex'
import { Overview } from './Overview'
import { Freshness, Glyph, Node, Pager, Related, Status, Traffic } from './WorkspaceParts'
import { pct, stamp, uptime, useSearchTerm, type Scope } from './workspaceShared'
import type { WorkspaceOptions as Options } from '@/lib/api'

type Navigation = { onOptions?: (next: Options, replace: boolean) => void }
export function FleetHome({ onOptions, ...props }: Options & Navigation) {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const admin = isSuperAdmin(user)
  const tenant = admin ? selected : user?.tenant_id
  if (!tenant && !admin) return null
  return (
    <Workspace
      key={JSON.stringify([tenant, onOptions ? props.mode : props])}
      tenant={tenant}
      initial={props}
      onOptions={onOptions}
    />
  )
}

function Workspace({
  tenant,
  initial,
  onOptions,
}: { tenant?: string | null; initial: Options } & Navigation) {
  const [local, set] = useState(initial)
  const active = useQuery({
    queryKey: ['workspace-active', tenant],
    enabled: initial.mode === 'overview' && !!tenant,
    queryFn: () => alertsApi.getAlerts(tenant!, { status: 'firing', per_page: 4, order:'severity' }),
    refetchInterval: 30000,
  })
  const event = active.isSuccess ? active.data.items.find(e => !e.acknowledged_at) ?? active.data.items[0] : undefined
  const freshness = useUIStore((s) => s.freshness)
  const options = useMemo(
    () =>
      onOptions
        ? { ...initial, freshness }
        : {
            ...local,
            freshness,
            incident:
              initial.mode === 'overview' ? (initial.incident ?? event?.device_id) : undefined,
          },
    [onOptions, initial, local, freshness, event?.device_id],
  )
  function change(v: Partial<Options>) {
    if (onOptions) onOptions({ ...options, ...v }, 'term' in v)
    else set((prev) => ({ ...prev, ...v }))
  }
  const q = useQuery({
    queryKey: ['workspace', tenant, options],
    queryFn: ({ signal }) => metricsApi.workspace(tenant, options, signal),
    refetchInterval: 30000,
    staleTime: 10000,
    gcTime: 60000,
    placeholderData: (previous, query) => {
      const previousOptions = query?.queryKey[2] as Options | undefined
      return query?.queryKey[1] === tenant && previousOptions?.incident === options.incident ? keepPreviousData(previous) : undefined
    },
  })
  const { user } = useAuth()
  const visible = q.data?.current?.id
  useEffect(() => {
    if (
      initial.incident &&
      visible === initial.incident &&
      window.matchMedia('(max-width: 830px)').matches
    ) {
      document.getElementById('branch-inspector')?.scrollIntoView({ block: 'start' })
    }
  }, [initial.incident, visible])
  useEffect(() => {
    if (
      onOptions &&
      q.isSuccess &&
      !q.isPlaceholderData &&
      !q.data.missing &&
      visible &&
      options.focus !== visible
    ) {
      onOptions({ ...options, focus: visible }, true)
    }
  }, [onOptions, q.isSuccess, q.isPlaceholderData, q.data, visible, options])
  if (q.isPending || q.isError) {
    const subject = { devices: 'devices', network: 'the topology view', overview: 'the overview' }[options.mode]
    if (q.isPending) return <p role="status">Loading {subject}…</p>
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3">
        Couldn’t load {subject}.
        <button
          type="button"
          className="rounded-md border px-3 py-1.5 text-sm hover:bg-panel disabled:opacity-60"
          disabled={q.isFetching}
          onClick={() => q.refetch()}
        >
          {q.isFetching ? 'Retrying…' : 'Retry'}
        </button>
      </div>
    )
  }
  const scope = { index: q.data, tenant, options, change }
  return (
    <div className="ws" aria-busy={q.isPlaceholderData}>
      {!q.data.total ? (
        <>
          <h1>No devices yet</h1>
          {tenant ? (
            <>
              <p className="mt-2 text-text-secondary">
                {canWrite(user) ? 'Add your first router and its readings appear here.' : 'An administrator can add the first one.'}
              </p>
              {canWrite(user) && (
                <Button asChild className="mt-5">
                  <Link to="/tenants/$tenantId/devices" params={{ tenantId: tenant }} search={{ add: 'true' }}>
                    Add a device
                  </Link>
                </Button>
              )}
              {options.mode === 'network' && (
                <div className="ws-links">
                  <DiscoveryMapsLink />
                </div>
              )}
            </>
          ) : (
            <p>Select an organization in the header.</p>
          )}
        </>
      ) : options.mode === 'overview' ? (
        <Overview {...scope} updated={q.dataUpdatedAt} active={active} />
      ) : (
        <Browser {...scope} />
      )}
    </div>
  )
}

function DiscoveryMapsLink() {
  return (
    <Link to="/topology" search={{ map: true }}>
      Discovery &amp; Dude maps ›
    </Link>
  )
}

function RecordPanel({ index, d, tenant, change }: Omit<Scope, 'options'> & { d: Device }) {
  const { user } = useAuth()
  const parent = index.parent,
    children = index.related
  return (
    <section className="min-w-0 space-y-5" aria-label="Device workspace">
      <div className="ws-line">
        <div>
          <h1>{d.hostname}</h1>
          <p>{[d.tenant_name, d.site_name, family(d), d.ip_address].filter(Boolean).join(' · ')}</p>
        </div>
        <div className="ws-acts">
          {connectable(d, canWrite(user)) && (
            <Connect tenantId={d.tenant_id} deviceId={d.id} deviceName={d.hostname} key={d.id} />
          )}
          <DeviceLink tenantId={d.tenant_id} deviceId={d.id} className="ws-button">Device details</DeviceLink>
        </div>
      </div>
      <div className="ws-facts">
        {['Status', 'CPU', 'Memory', 'Uptime'].map((label, i) => (
          <div key={label}>
            <small>{label}</small>
            <strong>
              {
                [
                  <Status key="status" d={d} />,
                  pct(d.last_cpu_load),
                  pct(d.last_memory_used_pct),
                  uptime(d.uptime_seconds),
                ][i]
              }
            </strong>
          </div>
        ))}
      </div>
      <p>
        Last contact {stamp(d.last_seen)}
        {needsReview(d) ? ' · Last known readings' : ''}
      </p>
      {d.device_type === 'proxmox' ? (
        <ProxmoxHistory
          url={'/api/tenants/' + d.tenant_id + '/integrations/proxmox/device/' + d.id}
        />
      ) : (
        <Traffic d={d} />
      )}
      <section className="ws-box">
        <div className="ws-line">
          <h2>Relationships</h2>
          <Link to="/topology" search={{ device: d.id }}>
            Topology ›
          </Link>
        </div>
        {parent && (
          <>
            <p>{d.relationship || 'Upstream'}</p>
            <Node d={parent} />
          </>
        )}
        {children.total > 0 && (
          <>
            <p>{children.total} downstream</p>
            <Related
              list={children}
              org={!tenant}
              change={(n) => change({ children: { [d.id]: n } })}
            />
          </>
        )}
        {!parent && !children.total && <p>No recorded dependencies.</p>}
      </section>
    </section>
  )
}
function Browser({ index, tenant, options, change }: Scope) {
  const { user } = useAuth()
  const selection = useFleetSelection(tenant)
  const { mode, focus, group: provider = '', site = '', issues: review = false } = options
  const network = mode === 'network'
  const filter = (v: Partial<Options>) => change({ ...v, page: 0, focus: undefined, children: {} })
  const [term, search] = useSearchTerm(options.term ?? '', (term) => filter({ term }))
  const { directory, branches: trees, current: device } = index
  const { page, pages } = network ? trees : directory
  const find = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const current = network ? -1 : directory.items.findIndex((d) => d.id === device?.id)
  const canOpen = !network && current >= 0 && !index.missing && (!focus || focus === device?.id)
  function select(offset: number) {
    const next = directory.items[current + offset]
    if (!next) return
    change({ focus: next.id, page: undefined, children: {} })
    document.getElementById('directory-' + next.id)?.scrollIntoView?.({ block: 'nearest' })
  }
  useShortcut('/', () => find.current?.focus())
  useShortcut('j', () => select(1), canOpen)
  useShortcut('k', () => select(-1), canOpen)
  useShortcut('Enter', () => {
    if (device) void navigate({
      to: '/tenants/$tenantId/devices/$deviceId',
      params: { tenantId: device.tenant_id, deviceId: device.id },
    })
  }, canOpen)
  const filters = (
    <div className="ws-controls">
      <input
        type="search"
        ref={find}
        placeholder="Find a device, IP or site"
        aria-label="Find a device"
        value={term}
        onChange={(e) => {
          search(e.target.value)
        }}
      />
      <NativeSelect
        aria-label="Platform"
        value={provider}
        onChange={(e) => {
          filter({ group: e.target.value })
        }}
      >
        <option value="">All platforms</option>
        {Object.keys(index.groups)
          .sort()
          .map((g) => (
            <option key={g}>{g}</option>
          ))}
      </NativeSelect>
      {!network && <NativeSelect aria-label="Status" value={options.status ?? ''} onChange={e => filter({status: e.target.value || undefined})}>
        <option value="">All statuses</option>
        <option value="online">Online</option>
        <option value="degraded">Degraded</option>
        <option value="offline">Offline</option>
        <option value="unknown">Not yet polled</option>
      </NativeSelect>}
      {!!index.sites.length && (
        <NativeSelect
          aria-label="Site"
          value={site}
          onChange={(e) => {
            filter({ site: e.target.value })
          }}
        >
          <option value="">All sites</option>
          {index.sites.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </NativeSelect>
      )}
      <label>
        <input
          type="checkbox"
          checked={review}
          onChange={(e) => {
            filter({ issues: e.target.checked })
          }}
        />{' '}
        Needs review
      </label>
      <Freshness />
    </div>
  )
  const pager = (
    <div className="ws-line">
      <small aria-live="polite">
        {index.matches} of {index.total} devices
        {network ? ' · ' + trees.total + (trees.total === 1 ? ' group' : ' groups') : ''}
      </small>
      <Pager
        page={page}
        pages={pages}
        change={(p) => {
          change({ page: p, focus: undefined, children: {} })
        }}
      />
    </div>
  )
  const single = trees?.total === 1 ? trees.items[0] : undefined
  const inspected = single && (single.related.items.find((d) => d.id === focus) ?? single.root)
  const missing = index.missing ? (
    <p role="alert">Device unavailable in this organization.</p>
  ) : null
  if (network)
    return (
      <>
        <div className="ws-line">
          <PageHeader>Topology</PageHeader>
          <div className="ws-links">
            <Link to="/map">Map</Link>
            {tenant && <DiscoveryMapsLink />}
          </div>
        </div>
        <p>
          Recorded dependencies. Select a device to inspect it. Filters keep its immediate
          connections in view.
        </p>
        {missing}
        {filters}
        {pager}
        {!trees.total ? (
          <p>No matching devices</p>
        ) : (
          <div className={single ? 'ws-investigation' : 'ws-forest map-paper'}>
            {trees.items.map(({ root, related: visible }) => (
              <section className={single ? 'ws-branch' : undefined} key={root.id}>
                <div className="ws-line">
                  <h3>{family(root)}</h3>
                  <small>
                    {visible.total ? visible.total + ' downstream' : 'No recorded links'}
                  </small>
                </div>
                <Node
                  destination={single ? '/topology' : undefined}
                  d={root}
                  selected={single ? inspected?.id : focus}
                  org={!tenant}
                />
                <Related
                  key={[root.id, term, site, provider, review].join(':')}
                  destination={single ? '/topology' : undefined}
                  list={visible}
                  change={(n) => change({ children: { ...options.children, [root.id]: n } })}
                  selected={focus}
                  org={!tenant}
                />
              </section>
            ))}
            {inspected && !index.missing && (
              <section className="ws-inspector">
                <div className="ws-line">
                  <h2>{inspected.hostname}</h2>
                  <Link to="/devices" search={{ device: inspected.id }}>
                    Open device
                  </Link>
                </div>
                <p>Last contact {stamp(inspected.last_seen)}</p>
                {inspected.device_type === 'proxmox' ? (
                  <ProxmoxHistory
                    url={
                      '/api/tenants/' +
                      inspected.tenant_id +
                      '/integrations/proxmox/device/' +
                      inspected.id
                    }
                  />
                ) : (
                  <Traffic d={inspected} key={inspected.id} />
                )}
              </section>
            )}
          </div>
        )}
      </>
    )
  return (
    <div className="ws-directory">
      <section className="ws-rail">
        <div className="ws-line">
          <PageHeader>Devices</PageHeader>
          {tenant && <nav aria-label="Device view" className="device-views">
            <span aria-current="page">List</span>
            <Link to="/tenants/$tenantId/devices" params={{ tenantId: tenant }}
              search={{search: term || undefined, platform: provider || undefined, site: site || undefined, issues: review || undefined, status: options.status}}>
              Table{selection.ids.size ? ` · ${selection.ids.size} selected` : ''}
            </Link>
          </nav>}
        </div>
        {filters}
        {pager}
        <div className="ws-list">
          {directory.items.map((d, i) => (
            <div key={d.id}>
              {(!i || family(directory.items[i - 1]) !== family(d)) && <small>{family(d)}</small>}
              <div className="flex items-center gap-2">
                {tenant && canWrite(user) && (
                  <input type="checkbox" aria-label={'Select ' + d.hostname}
                    checked={selection.ids.has(d.id)} onChange={() => selection.toggle(d.id)} />
                )}
              <button
                id={'directory-' + d.id}
                className={d.in_maintenance || d.stale ? 'with-context' : undefined}
                aria-pressed={device?.id === d.id}
                onClick={() => {
                  change({ focus: d.id, page: undefined, children: {} })
                }}
              >
                <Glyph d={d} />
                <span className="min-w-0 flex-1">
                  {d.hostname}
                  {!tenant && <small className="block">{d.tenant_name}</small>}
                </span>
                <Status d={d} />
              </button>
              </div>
            </div>
          ))}
        </div>
      </section>
      <div className="min-w-0">
        {missing}
        {device && !index.missing && (!focus || focus === device.id) ? (
          <RecordPanel key={device.id} d={device} tenant={tenant} index={index} change={change} />
        ) : (
          !index.missing && <p>No matching devices</p>
        )}
      </div>
    </div>
  )
}
