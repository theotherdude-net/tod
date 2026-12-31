import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import {
  useTrafficThreshold,
  activeNames,
  chartInterface,
} from '@/components/monitoring/TrafficThreshold'
import { UniFiInterfaces } from '@/components/monitoring/UniFiInterfaces'
import { useMemo, useState } from 'react'
import { createFileRoute } from '@tanstack/react-router'
import { useQueries, useQuery, type UseQueryResult } from '@tanstack/react-query'

import { metricsApi, type InventoryDevice, type InterfaceMetricPoint } from '@/lib/api'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { DeviceLink } from '@/components/ui/device-link'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import { formatDateTime } from '@/lib/utils'
import { formatBps } from '@/lib/formatBps'
import { TrafficChart } from '@/components/monitoring/TrafficChart'
import { getTimeRange, refreshEvery } from '@/components/monitoring/TimeRangeSelector'
import { FlowsView } from '@/components/monitoring/FlowsView'
import { telemetryApi } from '@/lib/telemetryApi'

export const Route = createFileRoute('/_authenticated/traffic')({ component: TrafficPage })
const HOURS: Record<string, number> = { '1h': 1, '6h': 6, '24h': 24, '7d': 168 }
const RANGE: Record<string, string> = { '1h': 'Last hour', '6h': 'Last 6 hours', '24h': 'Last 24 hours', '7d': 'Last 7 days' }

function DeviceTraffic({
  device,
  q,
  minimum,
  onFlows,
  named = false,
}: {
  minimum: number
  /** Say whose device it is, when the page shows more than one organization. */
  named?: boolean
  /** Present when flows can be read. Opens them for one interface. */
  onFlows?: (name: string) => void
  device: InventoryDevice
  q: UseQueryResult<InterfaceMetricPoint[]>
}) {
  const [iface, select] = useState('')
  const rows = q.data ?? []
  const visible = activeNames(rows, minimum)
  const all = new Set(rows.map((r) => r.interface))
  if (all.has(iface)) visible.add(iface)
  const names = [...visible].sort(
    (a, b) =>
      Number(a === 'lo') - Number(b === 'lo') ||
      Number(b === 'UniFi uplink') - Number(a === 'UniFi uplink'),
  )
  const display = (name: string) => {
    const label = rows.find((r) => r.interface === name)?.label
    return label ? label + ' · ' + name : name
  }
  const active = chartInterface(rows, names, iface)
  const data = rows.filter((r) => r.interface === active)
  const last = data.at(-1)
  return (
    <section className="min-w-0 rounded-lg border border-border bg-panel p-6">
      <div className="flex flex-wrap justify-between gap-2">
        <DeviceLink
          tenantId={device.tenant_id}
          deviceId={device.id}
          className="font-semibold"
        >
          {device.hostname}
        </DeviceLink>
        {names.length > 1 && (
          <NativeSelect
            aria-label={device.hostname + ' interface'}
            value={active}
            onChange={(e) => select(e.target.value)}
          >
            {names.map((n) => (
              <option key={n} value={n}>
                {display(n)}
              </option>
            ))}
          </NativeSelect>
        )}
      </div>
      <p className="text-sm text-text-muted">
        {named && device.tenant_name + ', '}{device.model ?? device.ip_address}
      </p>
      {q.isError ? (
        <p role="alert" className="mt-4 text-sm">
          {getErrorMessage(q.error, 'The traffic of this device did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : q.isLoading ? (
        <p role="status" className="mt-4 text-sm text-text-secondary">Loading traffic…</p>
      ) : !last ? (
        <p className="mt-4 text-sm text-text-muted">
          {rows.length
            ? 'Nothing here went above the minimum peak. Choose Show all to see it.'
            : 'No traffic readings in this range.'}
        </p>
      ) : (
        <>
          <div className="my-3 flex gap-6 text-lg font-medium tabular-nums">
            <span><span className="text-sm font-normal text-text-muted">RX</span> {last.avg_rx_bps == null ? '—' : formatBps(last.avg_rx_bps)}</span>
            <span><span className="text-sm font-normal text-text-muted">TX</span> {last.avg_tx_bps == null ? '—' : formatBps(last.avg_tx_bps)}</span>
          </div>
          <TrafficChart interfaceName={display(active)} data={data} />
          <p className="flex flex-wrap mt-3 justify-between gap-2 text-sm text-text-muted">
            {onFlows && active !== 'UniFi uplink' ? (
              <button
                className="text-accent hover:underline"
                aria-label={'Flows for ' + active + ' on ' + device.hostname}
                onClick={() => onFlows(active)}
              >
                Flows for {active}
              </button>
            ) : (
              <span />
            )}
            <span>Latest interval {formatDateTime(last.bucket)}</span>
          </p>
        </>
      )}
      {all.has('UniFi uplink') && (
        <UniFiInterfaces
          onSelectInterface={select}
          tenantId={device.tenant_id}
          deviceId={device.id}
        />
      )}
    </section>
  )
}
function TrafficPage() {
  const { minimum, control } = useTrafficThreshold()
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const admin = isSuperAdmin(user)
  const tenant = admin ? selected : user?.tenant_id
  const [range, setRange] = useState('1h')
  const [search, setSearch] = useState('')
  const [order, setOrder] = useState('peak')
  const [requestedPage, setPage] = useState(0)
  const [view, setView] = useState<'interfaces' | 'flows'>('interfaces')
  const [focus, setFocus] = useState<{ device: string; name: string }>()
  // Flows exist only with the optional collector. It is asked once, not polled.
  const collector = useQuery({
    queryKey: ['telemetry-sources', tenant],
    queryFn: () => telemetryApi.sources(tenant!),
    enabled: !!tenant,
    staleTime: 300000,
  })
  const flows = !!tenant && !!collector.data?.collector_enabled && view === 'flows'
  const peakRange = order === 'peak' ? range : undefined
  const q = useQuery({
    queryKey: ['fleet-summary', tenant, admin, peakRange],
    queryFn: () => metricsApi.inventory(tenant, peakRange),
    enabled: !!tenant || admin,
    staleTime: peakRange ? 120000 : 30000,
    retry: peakRange ? false : 1,
    refetchInterval: (query) => peakRange
      ? (query.state.status === 'error' ? false : 120000)
      : 30000,
  })
  const devices = useMemo(() => {
    const term = search.trim().toLowerCase()
    return (q.data ?? []).filter(d =>
      !term || (d.hostname + ' ' + d.ip_address + ' ' + d.tenant_name).toLowerCase().includes(term),
    ).sort((a, b) =>
      (peakRange ? (b.peak_bps ?? -1) - (a.peak_bps ?? -1) : 0) ||
      a.hostname.localeCompare(b.hostname) || a.id.localeCompare(b.id),
    )
  }, [q.data, search, peakRange])
  const page = Math.min(requestedPage, Math.max(0, Math.ceil(devices.length / 12) - 1))
  const visible = devices.slice(page * 12, page * 12 + 12)
  const samples = useQueries({
    queries: visible.map((d) => ({
      queryKey: ['traffic-view', d.tenant_id, d.id, range],
      queryFn: () => {
        const { start, end } = getTimeRange(range, '', '')
        return metricsApi.interfaces(d.tenant_id, d.id, start, end)
      },
      refetchInterval: refreshEvery(range),
      // Charts that are not on screen are not polled.
      enabled: view === 'interfaces',
    })),
  })
  return (
    <>
      <PageHeader>Traffic</PageHeader>
      <p className="mb-5 mt-2 text-text-secondary">
        {flows ? 'Who and what the traffic belongs to, as the routers report it.' : 'Averages for every device. The busiest comes first, by its highest peak on any interface.'}
      </p>
      {tenant && collector.data?.collector_enabled && (
        <div role="group" aria-label="Traffic view" className="place-tabs !mb-5">
          {(['interfaces', 'flows'] as const).map((v) => (
            <button
              key={v}
              aria-pressed={view === v}
              className="capitalize"
              onClick={() => {
                setView(v)
                setFocus(undefined)
              }}
            >
              {v}
            </button>
          ))}
        </div>
      )}
      {!flows && (
        <div className="mb-5 flex flex-wrap items-center gap-2">
          <Input
            type="search"
            aria-label="Find a device"
            placeholder="Name or address"
            className="w-56"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
              setPage(0)
            }}
          />
          <NativeSelect value={range} onChange={(e) => {setRange(e.target.value); setPage(0)}} aria-label="Time range">
            {Object.entries(RANGE).map(([r, words]) => <option key={r} value={r}>{words}</option>)}
          </NativeSelect>
          <NativeSelect value={order} onChange={(e) => {setOrder(e.target.value); setPage(0)}} aria-label="Sort devices">
            <option value="peak">Busiest first</option>
            <option value="name">By name</option>
          </NativeSelect>
          {control}
        </div>
      )}
      {flows ? (
        <FlowsView
          key={focus ? focus.device + focus.name : 'all'}
          tenant={tenant}
          devices={q.data ?? []}
          gaps={collector.data?.gaps}
          focus={focus}
          hours={focus ? HOURS[range] : 1}
        />
      ) : <>
      {q.isError ? (
        <div role="alert" className="mb-5 flex flex-wrap items-center gap-3 text-sm">
          <span>
            {getErrorMessage(q.error, peakRange ? 'The busiest devices could not be worked out.' : 'The devices did not load.')}
            {q.data && ' Showing the last results.'}
          </span>
          {peakRange && (
            <Button size="sm" variant="secondary" onClick={() => { setOrder('name'); setPage(0) }}>Show by name</Button>
          )}
          <Button size="sm" variant="secondary" disabled={q.isFetching} onClick={() => void q.refetch()}>Try again</Button>
        </div>
      ) : q.isLoading ? (
        <p role="status">{peakRange ? 'Finding the busiest devices…' : 'Loading devices…'}</p>
      ) : !devices.length ? (
        <p className="text-text-secondary">{search.trim() ? 'No device matches.' : 'No devices yet.'}</p>
      ) : null}
      <div className="grid gap-5 lg:grid-cols-2">
        {visible.map((device, i) => (
          <DeviceTraffic
            key={device.id}
            device={device}
            q={samples[i]}
            minimum={minimum}
            named={!tenant}
            onFlows={
              collector.data?.collector_enabled && device.tenant_id === tenant
                ? (name) => {
                    setFocus({ device: device.id, name })
                    setView('flows')
                  }
                : undefined
            }
          />
        ))}
      </div>
      {(page > 0 || devices.length > 12) && (
        <div className="mt-5 flex items-center gap-2 text-sm text-text-secondary">
          <Button size="sm" variant="secondary" disabled={!page} onClick={() => setPage(page - 1)}>Previous</Button>
          <Button size="sm" variant="secondary" disabled={(page + 1) * 12 >= devices.length} onClick={() => setPage(page + 1)}>Next</Button>
          <span className="ml-1">{page * 12 + 1} to {Math.min(devices.length, page * 12 + 12)} of {devices.length}</span>
        </div>
      )}
      </>}
    </>
  )
}
