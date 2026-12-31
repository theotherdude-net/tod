import { formatDateTime } from '@/lib/utils'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { LineChart, Line, XAxis, YAxis, ResponsiveContainer, Tooltip, Legend } from 'recharts'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'

type Resource = {
  identity: { source_id: string }
  name: string
  resource_id: string
  kind: 'node' | 'qemu' | 'lxc' | 'storage'
  model: string
  node: string | null
  source_state: string
  status: string
  disk_bytes: number | null
  capacity_bytes: number | null
  memory_bytes: number | null
  gaps: string[]
  sample: {
    cpu_percent: number | null
    memory_percent: number | null
    uptime_seconds: number | null
    rx_bps: number | null
    tx_bps: number | null
  } | null
}
type Snapshot = {
  synced: string | null
  devices: Resource[]
  health?: { payload: { error?: string } }
}
type Reading = { observed_at: string; payload: Resource }
const SHOWN = 50
const percent = (v?: number | null) => (v == null ? '—' : v.toFixed(1) + '%')
const bytes = (v: number | null) =>
  v == null
    ? '—'
    : v >= 2 ** 40
      ? (v / 2 ** 40).toFixed(2) + ' TiB'
      : (v / 2 ** 30).toFixed(1) + ' GiB'
const disk = (d: Resource) =>
  d.disk_bytes == null || !d.capacity_bytes ? null : (100 * d.disk_bytes) / d.capacity_bytes
const rate = (v?: number | null) =>
  v == null ? '—' : v >= 1e6 ? (v / 1e6).toFixed(2) + ' Mbps' : (v / 1000).toFixed(1) + ' kbps'
const guest = (d: Resource) => d.kind === 'qemu' || d.kind === 'lxc'
const summary = (d: Resource) =>
  d.kind === 'storage'
    ? bytes(d.disk_bytes) + ' / ' + bytes(d.capacity_bytes) + ' · ' + percent(disk(d))
    : 'CPU ' + percent(d.sample?.cpu_percent) + ' · RAM ' + percent(d.sample?.memory_percent)

function Graph({ rows, series, unit }: { rows: Reading[]; series: string[]; unit: string }) {
  const data = rows.map(({ observed_at, payload: d }) => ({
    time: Date.parse(observed_at),
    CPU: d.sample?.cpu_percent,
    Memory: d.sample?.memory_percent,
    Storage: disk(d),
    RX: d.sample?.rx_bps,
    TX: d.sample?.tx_bps,
  }))
  if (!data.some((r) => series.some((k) => r[k as keyof typeof r] != null)))
    return (
      <p>
        {unit === 'bps'
          ? 'Traffic rates require two consecutive counter samples.'
          : 'No samples for this period.'}
      </p>
    )
  return (
    <div className="h-48 w-full text-xs">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ right: 18 }}>
          <XAxis
            dataKey="time"
            type="number"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t) =>
              new Date(t).toLocaleTimeString([], {
                hourCycle: 'h23', hour: '2-digit',
                minute: '2-digit',
              })
            }
          />
          <YAxis
            width={70}
            domain={unit === '%' ? [0, 100] : [0, 'auto']}
            tickFormatter={(v) => (unit === '%' ? v + '%' : rate(v))}
          />
          <Tooltip
            labelFormatter={(v) => formatDateTime(Number(v))}
            formatter={(v) => (unit === '%' ? percent(Number(v)) : rate(Number(v)))}
            contentStyle={{
              background: 'var(--color-bg-panel)',
              color: 'inherit',
            }}
          />
          <Legend />
          {series.map((s, i) => (
            <Line
              key={s}
              type="linear"
              dataKey={s}
              stroke={i ? '#d97706' : '#0284c7'}
              dot={{ r: 2 }}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

function Detail({ base, d }: { base: string; d: Resource }) {
  const url = base + '/devices/' + d.identity.source_id + '/history'
  return <ProxmoxHistory url={url} resource={d} />
}

export function ProxmoxHistory({ url, resource }: { url: string; resource?: Resource }) {
  const q = useQuery({
    queryKey: ['pve-history', url],
    queryFn: async () => (await api.get<Reading[]>(url)).data,
    refetchInterval: 60000,
  })
  const rows = q.data?.slice().reverse() ?? []
  const d = resource ?? q.data?.[0]?.payload
  if (!d)
    return (
      <p>
        {q.isPending
          ? 'Loading history…'
          : q.isError
            ? 'History unavailable.'
            : 'No observations in the last seven days.'}
      </p>
    )
  const up = d.sample?.uptime_seconds
  return (
    <section className="space-y-3 rounded border border-border-default bg-panel p-4 text-sm">
      <p>
        {d.model} · {d.resource_id} · {d.source_state}
        {d.node && guest(d) && ' · Host ' + d.node}
        {q.data?.[0] && ' · Observed ' + formatDateTime(q.data[0].observed_at)}
      </p>
      {d.kind !== 'storage' && (
        <p>
          Uptime{' '}
          {up == null
            ? '—'
            : Math.floor(up / 86400) +
              'd ' +
              Math.floor((up / 3600) % 24) +
              'h ' +
              Math.floor((up / 60) % 60) +
              'm'}{' '}
          · RAM capacity {bytes(d.memory_bytes)}
        </p>
      )}
      <p>
        {guest(d)
          ? 'Provisioned disk ' + bytes(d.capacity_bytes)
          : 'Disk ' + bytes(d.disk_bytes) + ' of ' + bytes(d.capacity_bytes)}
      </p>
      {guest(d) && (
        <p>
          RX {rate(d.sample?.rx_bps)} · TX {rate(d.sample?.tx_bps)}
        </p>
      )}
      {d.gaps.length > 0 && <p>Unavailable · {d.gaps.join(', ')}</p>}
      {q.isError ? (
        <p role="alert">History unavailable</p>
      ) : q.isPending ? (
        <p>Loading history…</p>
      ) : (
        <>
          <p className="text-text-secondary">Last seven days · {rows.length} observations</p>
          <Graph
            rows={rows}
            series={d.kind === 'storage' ? ['Storage'] : ['CPU', 'Memory']}
            unit="%"
          />
          {guest(d) && <Graph rows={rows} series={['RX', 'TX']} unit="bps" />}
        </>
      )}
    </section>
  )
}

export function ProxmoxResources({ base, label }: { base: string; label: string }) {
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState('')
  const [filter, setFilter] = useState('')
  const q = useQuery({
    queryKey: ['pve', base],
    enabled: open,
    queryFn: async () => (await api.get<Snapshot>(base + '/monitor')).data,
    refetchInterval: 60000,
  })
  const devices = q.data?.devices ?? []
  const shown = devices
    .filter((d) =>
      [d.name, d.node, d.model, d.resource_id]
        .join(' ')
        .toLowerCase()
        .includes(filter.toLowerCase()),
    )
    .sort(
      (a, b) =>
        (a.node ?? '').localeCompare(b.node ?? '') ||
        Number(b.kind === 'node') - Number(a.kind === 'node') ||
        a.resource_id.localeCompare(b.resource_id),
    )
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        View resources
      </Button>
      <DialogContent className="max-w-4xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{label} · Proxmox VE</DialogTitle>
          <DialogDescription>
            Read only ·{' '}
            {q.data?.synced
              ? 'Last sync ' + formatDateTime(q.data.synced)
              : 'Awaiting first sync'}
          </DialogDescription>
        </DialogHeader>
        {q.isError && (
          <p role="alert" className="text-sm text-error">
            {getErrorMessage(q.error, 'Could not load Proxmox resources.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void q.refetch()}>Try again</Button>
          </p>
        )}
        {!q.data ? !q.isError && (
          <p>Loading resources…</p>
        ) : (
          <>
            {(q.data.health?.payload.error ||
              (q.data.synced && q.dataUpdatedAt - Date.parse(q.data.synced) > 600000)) && (
              <p role="alert">{q.data.health?.payload.error} Showing last known data.</p>
            )}
            <div className="text-sm">
              {devices.filter((d) => d.kind === 'node').length} nodes ·{' '}
              {devices.filter(guest).length} guests ·{' '}
              {devices.filter((d) => d.kind === 'storage').length} storage pools
            </div>
            <Input
              type="search"
              aria-label="Filter Proxmox resources"
              placeholder="Filter by host, name, type or ID"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            {!shown.length && (
              <p>{devices.length ? 'No matching resources.' : 'No resources synced yet.'}</p>
            )}
            {shown.slice(0, SHOWN).map((d) => (
              <div key={d.identity.source_id} className="border-b border-border-subtle pb-2">
                <button
                  type="button"
                  aria-expanded={selected === d.identity.source_id}
                  className="grid w-full items-center gap-2 py-2 text-left text-sm md:grid-cols-[2fr_1fr_2fr]"
                  onClick={() =>
                    setSelected(selected === d.identity.source_id ? '' : d.identity.source_id)
                  }
                >
                  <span className="break-all">
                    <strong>{d.name}</strong>
                    <span className="block text-text-secondary">
                      {d.model} · {d.node} · {d.resource_id}
                    </span>
                  </span>
                  <span className={d.status === 'online' ? 'text-success' : 'text-text-secondary'}>
                    {d.source_state}
                  </span>
                  <span className="tabular-nums">{summary(d)}</span>
                </button>
                {selected === d.identity.source_id && <Detail base={base} d={d} />}
              </div>
            ))}
            {shown.length > SHOWN && <p className="text-sm text-text-muted">Showing {SHOWN} of {shown.length}. Type part of a name to find the others.</p>}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
