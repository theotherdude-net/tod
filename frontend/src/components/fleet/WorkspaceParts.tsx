import { NativeSelect } from '@/components/ui/native-select'
import { DeviceStatus } from '@/components/ui/device-status'
import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import {
  ChevronLeft,
  ChevronRight,
  Network,
  Router,
  Monitor,
  Server,
  Wifi,
  ArrowUpRight,
} from 'lucide-react'
import { metricsApi, type FleetDevice as Device } from '@/lib/api'
import { useUIStore } from '@/lib/store'
import { TrafficChart } from '@/components/monitoring/TrafficChart'
import { activeNames, chartInterface, useTrafficThreshold } from '@/components/monitoring/TrafficThreshold'
import { getTimeRange } from '@/components/monitoring/TimeRangeSelector'
import { formatBps } from '@/lib/formatBps'
import { family } from './fleetIndex'
import { stamp } from './workspaceShared'
import type { FleetPage } from '@/lib/api'

function isUniFiGateway(model: string) {
  return /^(?:udr|udm|uxg|ucg)/i.test(model) || /\b(?:gateway|dream router)\b/i.test(model)
}

function isUniFiSwitch(model: string) {
  return /^usw/i.test(model) || /\bswitch\b/i.test(model)
}

export function Glyph({ d }: { d: Device }) {
  const Icon =
    d.device_type === 'proxmox'
      ? d.model?.includes('Node')
        ? Server
        : Monitor
      : d.unifi_linked
        ? isUniFiGateway(d.model ?? '')
          ? Router
          : isUniFiSwitch(d.model ?? '')
            ? Network
            : Wifi
        : d.device_type === 'routeros'
          ? Router
          : Network
  return (
    <span className="ws-icon">
      <Icon size={21} />
    </span>
  )
}
export function Freshness() {
  const freshness = useUIStore((s) => s.freshness)
  const set = useUIStore((s) => s.setFreshness)
  return (
    <label className="text-sm text-text-secondary">
      Contact stale after{' '}
      <NativeSelect
        className="p-1 bg-panel"
        value={freshness}
        onChange={(e) => set(Number(e.target.value))}
      >
        {[2, 5, 10, 15, 30, 60, 360, 1440].map((n) => (
          <option key={n} value={n}>
            {n} min
          </option>
        ))}
      </NativeSelect>
    </label>
  )
}
export function Status({ d }: { d: Device }) {
  return <DeviceStatus maintenance={d.in_maintenance} status={d.status} stale={d.stale} />
}
export function Traffic({
  d,
  compact = false,
  context,
}: {
  d: Device
  compact?: boolean
  context?: string
}) {
  const [iface, set] = useState('')
  const { minimum, control } = useTrafficThreshold()
  const query = useQuery({
    queryKey: ['traffic-view', d.tenant_id, d.id, '1h'],
    queryFn: () => {
      const { start, end } = getTimeRange('1h', '', '')
      return metricsApi.interfaces(d.tenant_id, d.id, start, end)
    },
    refetchInterval: 30000,
  })
  const rows = query.data ?? []
  const names = [...activeNames(rows, minimum)].sort()
  const current = chartInterface(rows, names, iface)
  const data = rows.filter((r) => r.interface === current)
  const last = data.at(-1)
  const freshness = useUIStore((s) => s.freshness)
  const stale = last && query.dataUpdatedAt - Date.parse(last.bucket) > freshness * 60000
  const peak = (key: 'avg_rx_bps' | 'avg_tx_bps') => {
    const values = data.flatMap((r) => (r[key] == null ? [] : [r[key]]))
    return values.length ? formatBps(Math.max(...values)) : '—'
  }
  return (
    <section className="ws-box">
      <div className="ws-line">
        <h2>
          {compact ? (
            <Link to="/devices" search={{ device: d.id }}>
              {context ?? d.hostname} <ArrowUpRight className="inline" size={15} />
            </Link>
          ) : (
            'Interface traffic'
          )}
        </h2>
        {!!names.length && (
          <NativeSelect aria-label="Interface" value={current} onChange={(e) => set(e.target.value)}>
            {names.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </NativeSelect>
        )}
      </div>
      {query.isError ? (
        <p role="alert">Traffic unavailable</p>
      ) : query.isPending ? (
        <p>Loading rates…</p>
      ) : !last ? (
        <p>
          {rows.length
            ? 'No interfaces above the selected threshold.'
            : 'No interface samples in the last hour.'}
        </p>
      ) : (
        <>
          {stale && <p role="status">Last known rates · no recent samples</p>}
          <div className="ws-rates">
            {[last.avg_rx_bps, last.avg_tx_bps].map((v, i) => (
              <div key={i}>
                <small>{i ? 'Transmit' : 'Receive'}</small>
                <strong>{v == null ? '—' : formatBps(v)}</strong>
              </div>
            ))}
          </div>
          <TrafficChart data={data} interfaceName={current} hourEnding={query.dataUpdatedAt} />
          <small>
            Last hour · Peak averages RX {peak('avg_rx_bps')} · TX {peak('avg_tx_bps')}
            <br />
            Latest interval {stamp(last.bucket)}
          </small>
        </>
      )}
      {!compact && rows.length > 0 && control}
    </section>
  )
}
export function Pager({
  page,
  pages,
  change,
}: {
  page: number
  pages: number
  change: (i: number) => void
}) {
  if (pages <= 1) return null
  return (
    <div className="ws-pager">
      <button aria-label="Previous page" disabled={!page} onClick={() => change(page - 1)}>
        <ChevronLeft size={17} />
      </button>
      <small>
        {page + 1} / {pages}
      </small>
      <button aria-label="Next page" disabled={page + 1 >= pages} onClick={() => change(page + 1)}>
        <ChevronRight size={17} />
      </button>
    </div>
  )
}
export function Node({
  d,
  selected,
  org,
  destination,
  child = false,
}: {
  d: Device
  selected?: string
  org?: boolean
  destination?: '/' | '/topology'
  child?: boolean
}) {
  return (
    <Link
      to={destination ?? '/devices'}
      search={{ device: d.id }}
      aria-current={selected === d.id ? 'true' : undefined}
      className={'ws-node ' + (selected === d.id ? 'focused ' : '') + (child ? 'child' : '')}
    >
      <Glyph d={d} />
      <div className="min-w-0 flex-1">
        <h3>{d.hostname}</h3>
        <small>
          {org ? d.tenant_name + ' · ' : ''}
          {child
            ? d.relationship === 'Upstream'
              ? ''
              : d.relationship
            : d.site_name || d.model || family(d)}
        </small>
      </div>
      <Status d={d} />
    </Link>
  )
}
export function Related({
  destination,
  list,
  selected,
  org,
  change,
}: {
  destination?: '/' | '/topology'
  list: FleetPage
  selected?: string
  org?: boolean
  change: (n: number) => void
}) {
  return (
    <>
      {list.items.map((d) => (
        <Node destination={destination} key={d.id} d={d} selected={selected} child org={org} />
      ))}
      <Pager page={list.page} pages={list.pages} change={change} />
    </>
  )
}
