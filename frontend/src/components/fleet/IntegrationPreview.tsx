import { NativeSelect } from '@/components/ui/native-select'
import { confirmAction } from '@/components/ui/confirm-action'
import { UniFiPorts } from './UniFiPorts'
import { useAuth } from '@/lib/auth'
import { UniFiSetup } from './UniFiSetup'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Cable, ChevronDown, ChevronRight, RefreshCw } from 'lucide-react'
import { isAxiosError } from 'axios'
import { api } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { formatDateTime, formatUptime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

type Source = {
  managed?: boolean
  local?: boolean
  id: string
  label: string
  provider: string
  site_id: string
}
type Device = {
  identity: { source_id: string; provider: string }
  name: string
  address: string | null
  model: string | null
  firmware: string | null
  status: 'online' | 'offline' | 'unknown'
  capabilities: string[]
}
type Page = {
  linked?: Record<string, string>
  total: number
  next_offset: number | null
  devices: Device[]
  candidates: Record<string, Device[]>
}
type Sample = {
  radios?: { frequencyGHz: number | null; txRetriesPct: number | null }[]
  retrieved_at: string
  last_heartbeat: string | null
  uptime_seconds: number | null
  memory_percent: number | null
  cpu_percent: number | null
  rx_bps: number | null
  tx_bps: number | null
}

function usePreview<T>(url: string, refetchInterval: number | false = false) {
  return useQuery({
    queryKey: ['integration-preview', url],
    queryFn: async ({ signal }) => (await api.get<T>(url, { signal })).data,
    refetchInterval,
    retry: false,
    refetchOnWindowFocus: false,
    gcTime: 0,
  })
}

function Failure({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 py-3 text-sm text-error">
      {isAxiosError(error) ? getErrorMessage(error, 'Could not load this preview.') : 'Could not load this preview.'}
      <Button variant="secondary" size="sm" onClick={retry}>
        Retry
      </Button>
    </div>
  )
}

function Stats({ url }: { url: string }) {
  const query = usePreview<Sample>(url)
  if (query.isError) return <Failure error={query.error} retry={() => void query.refetch()} />
  if (!query.data) return <p role="status">Loading statistics…</p>
  const sample = query.data
  const pct = (value: number | null) => (value == null ? '—' : value.toLocaleString() + '%')
  const rate = (value: number | null) => (value == null ? '—' : value.toLocaleString() + ' bps')
  const fields = [
    ...(sample.radios ?? []).map((r) => [
      (r.frequencyGHz ?? '—') + ' GHz retries',
      pct(r.txRetriesPct),
    ]),
    ['CPU', pct(sample.cpu_percent)],
    ['Memory', pct(sample.memory_percent)],
    ['Uptime', sample.uptime_seconds === 0 ? '0s' : formatUptime(sample.uptime_seconds)],
    ['Uplink RX', rate(sample.rx_bps)],
    ['Uplink TX', rate(sample.tx_bps)],
    ['Last heartbeat', formatDateTime(sample.last_heartbeat)],
  ]
  return (
    <div className="bg-elevated rounded-sm p-3 mb-2">
      <dl className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        {fields.map(([label, value]) => (
          <div key={label}>
            <dt className="text-text-muted">{label}</dt>
            <dd className="font-medium tabular-nums break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-text-secondary">
        Retrieved {formatDateTime(sample.retrieved_at)} · — unavailable
      </p>
    </div>
  )
}

export function Inventory({
  base,
  managed,
  onPorts,
}: {
  base: string
  managed: boolean
  onPorts: () => void
}) {
  const cache = useQueryClient()
  const [chosen, choose] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  const [pages, setPages] = useState([0])
  const [selected, setSelected] = useState<string>()
  const offset = pages[pages.length - 1]
  const query = usePreview<Page>(base + '/inventory?limit=25&offset=' + offset)
  if (query.isError) return <Failure error={query.error} retry={() => void query.refetch()} />
  if (!query.data) return <p role="status">Loading inventory…</p>
  const { devices, total, next_offset, candidates, linked = {} } = query.data
  const available = devices
    .filter((d) => !linked[d.identity.source_id] && d.address && !candidates[d.address]?.length)
    .map((d) => d.identity.source_id)
  const selectedIds = available.filter((id) => chosen.includes(id))
  async function add() {
    setSaving(true)
    setNotice('')
    setError('')
    try {
      const response = await api.post<{ linked: Record<string, string> }>(
        base + '/link',
        { source_ids: selectedIds },
        { timeout: 90000 },
      )
      const count = Object.keys(response.data.linked).length
      choose([])
      setNotice(
        'Added ' + count + ' to Devices. Allow up to five minutes for the first UniFi readings.',
      )
      await query.refetch()
      void cache.invalidateQueries({ queryKey: ['devices'] })
      void cache.invalidateQueries({
        queryKey: ['unifi-ports', base + '/ports'],
      })
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(
        typeof detail === 'string'
          ? detail
          : 'Refresh inventory to check which devices were added.',
      )
    } finally {
      setSaving(false)
    }
  }
  const move = (next: number[]) => {
    setSelected(undefined)
    choose([])
    setPages(next)
  }
  return (
    <section className="text-sm space-y-3">
      <div className="flex items-center justify-between gap-2">
        <strong>
          {total} adopted {total === 1 ? 'device' : 'devices'}
        </strong>
        <Button
          size="sm"
          variant="ghost"
          disabled={query.isFetching}
          onClick={() => {
            setSelected(undefined)
            void query.refetch()
          }}
        >
          <RefreshCw className="w-3 h-3" /> Refresh
        </Button>
      </div>
      {managed && (
        <div className="space-y-2 rounded-lg bg-elevated p-4">
          <h3 className="text-sm font-medium">Choose devices to monitor</h3>
          <p>
            Selected devices appear in Devices using UniFi data. Entries without an address or with
            an address already in use are skipped.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={available.length > 0 && selectedIds.length === available.length}
                disabled={saving || !available.length}
                onChange={(e) => choose(e.target.checked ? available : [])}
              />
              Select this page
            </label>
            <Button size="sm" disabled={!selectedIds.length || saving} onClick={() => void add()}>
              {saving ? 'Adding…' : 'Add to Devices (' + selectedIds.length + ')'}
            </Button>
            {devices.some((d) => linked[d.identity.source_id]) && (
              <Button size="sm" variant="secondary" onClick={onPorts}>
                Optional SNMP setup
              </Button>
            )}
          </div>
          {notice && <p role="status">{notice}</p>}
          {error && (
            <p role="alert" className="text-error">
              {error}
            </p>
          )}
        </div>
      )}
      {!devices.length && <p>No devices on this page.</p>}
      <ul className="divide-y divide-border-subtle border-y border-border-subtle">
        {devices.map((device) => {
          const id = device.identity.source_id
          const open = selected === id
          const matches = device.address ? (candidates[device.address] ?? []) : []
          const Icon = open ? ChevronDown : ChevronRight
          return (
            <li key={id}>
              <div className="flex items-center gap-2">
                {managed && !linked[id] && (
                  <input
                    type="checkbox"
                    aria-label={'Monitor ' + device.name}
                    disabled={saving || !available.includes(id)}
                    checked={selectedIds.includes(id)}
                    onChange={(e) =>
                      choose(
                        e.target.checked ? [...chosen, id] : chosen.filter((value) => value !== id),
                      )
                    }
                  />
                )}
                <button
                  className="flex items-center gap-2 py-3 w-full text-left hover:bg-elevated"
                  aria-expanded={open}
                  disabled={!device.capabilities.includes('latest_metrics')}
                  onClick={() => setSelected(open ? undefined : id)}
                >
                  <Icon className="w-4 h-4 shrink-0 text-text-muted" />
                  <span className="flex-1 min-w-0 break-words">
                    <strong className="block text-sm">{device.name}</strong>
                    <span className="text-text-secondary">
                      {[device.address, device.model, device.firmware].filter(Boolean).join(' · ')}
                    </span>
                    {!linked[id] && matches.length > 0 && (
                      <span className="block text-warning mt-1">
                        Same IP in TOD:{' '}
                        {matches.map((m) => m.name + ' (' + m.identity.provider + ')').join(', ')}
                      </span>
                    )}
                  </span>
                  <span className="capitalize">{device.status}</span>
                </button>
                {linked[id] && (
                  <a
                    className="shrink-0 text-accent underline"
                    href={
                      base.split('/integrations')[0].replace('/api/', '/') +
                      '/devices/' +
                      linked[id]
                    }
                  >
                    Open device
                  </a>
                )}
              </div>
              {open && <Stats url={base + '/devices/' + encodeURIComponent(id) + '/latest'} />}
            </li>
          )
        })}
      </ul>
      {(offset > 0 || next_offset != null) && (
        <div className="flex gap-2 items-center justify-between">
          <Button
            size="sm"
            variant="secondary"
            disabled={!offset}
            onClick={() => move(pages.slice(0, -1))}
          >
            Previous
          </Button>
          <span>
            {offset + 1}–{offset + devices.length} of {total}
          </span>
          <Button
            size="sm"
            variant="secondary"
            disabled={next_offset == null}
            onClick={() => next_offset != null && move([...pages, next_offset])}
          >
            Next
          </Button>
        </div>
      )}
    </section>
  )
}

type Observed = Device & {
  parent: string | null
  gaps: string[]
  sample: Sample | null
}
type Snapshot = {
  enabled: boolean
  synced: string | null
  health?: {
    observed_at: string
    payload: { error?: string; partial: number }
  }
  devices: Observed[]
}
type Clients = {
  data: {
    id: string | null
    name?: string
    type: string
    ipAddress?: string
  }[]
  totalCount: number
}
type Agent = {
  id: string
  label: string
  checks: {
    name: string
    stale: boolean
    last?: {
      observed_at: string
      payload: { state: string; output: string; perfdata: string }
    }
  }[]
}

function Services({ base }: { base: string }) {
  const q = usePreview<Agent[]>(base + '/remote-checks', 30000)
  if (q.isError && !q.data) return <Failure error={q.error} retry={() => void q.refetch()} />
  if (!q.data) return <p>Loading service checks…</p>
  if (!q.data.length) return <p>No remote pollers configured.</p>
  return (
    <>
      {q.isError && <Failure error={q.error} retry={() => void q.refetch()} />}
      {q.data.map((agent) => (
        <section key={agent.id}>
          <strong>{agent.label}</strong>
          {agent.checks.map(({ name, stale, last }) => (
            <div key={name} className="border-b border-border-default py-2 text-sm break-words">
              <strong>{name}</strong> ·{' '}
              <span className={stale || last?.payload.state !== 'OK' ? 'text-warning' : ''}>
                {stale ? 'Stale' : last?.payload.state}
              </span>
              {last && (
                <>
                  <p>
                    {formatDateTime(last.observed_at)} · {last.payload.state} ·{' '}
                    {last.payload.output}
                  </p>
                  <code>{last.payload.perfdata}</code>
                </>
              )}
            </div>
          ))}
        </section>
      ))}
    </>
  )
}

function Connected({ base }: { base: string }) {
  const [offset, setOffset] = useState(0)
  const q = usePreview<Clients>(base + '/clients?offset=' + offset)
  if (q.isError) return <Failure error={q.error} retry={() => void q.refetch()} />
  if (!q.data) return <p>Loading clients…</p>
  const { totalCount, data } = q.data
  return (
    <section className="text-sm">
      <strong>{totalCount} connected clients</strong>
      {data.map((c, i) => (
        <p key={c.id ?? offset + i} className="py-2 break-words border-b border-border-default">
          {c.name || c.ipAddress || c.id || 'VPN session'} · {c.type} {c.name && c.ipAddress}
        </p>
      ))}
      <Button
        variant="ghost"
        disabled={!offset}
        onClick={() => setOffset(Math.max(0, offset - 25))}
      >
        Previous
      </Button>
      <Button
        variant="ghost"
        disabled={offset + data.length >= totalCount}
        onClick={() => setOffset(offset + data.length)}
      >
        Next
      </Button>
    </section>
  )
}

type Reading = { observed_at: string; payload: Observed }

function Trend({
  rows,
  now,
  traffic = false,
}: {
  rows: Reading[]
  now: number
  traffic?: boolean
}) {
  const metrics = traffic
    ? (['rx_bps', 'tx_bps'] as const)
    : (['cpu_percent', 'memory_percent'] as const)
  const points = rows.filter((r) => now - Date.parse(r.observed_at) <= 86400000)
  const windowMs = Math.min(
    86400000,
    Math.max(900000, now - Date.parse(points.at(-1)?.observed_at ?? '') || 0),
  )
  const peak = Math.max(1, ...points.flatMap((r) => metrics.map((m) => r.payload.sample?.[m] ?? 0)))
  const scale = traffic ? peak : 100
  const labels = traffic ? ['RX', 'TX'] : ['CPU', 'Memory']
  const fmt = (n: number) => (traffic ? n.toLocaleString() + ' bps' : n + '%')
  const title = traffic ? 'Uplink traffic' : 'CPU and memory'
  return (
    <figure className="mb-3">
      <figcaption>
        {title} · last {Math.ceil(windowMs / 60000)} min · 0–{fmt(scale)}
      </figcaption>
      <svg
        role="img"
        aria-label={traffic ? 'Uplink traffic rates' : 'CPU and memory percentages'}
        viewBox="0 0 600 108"
        className="w-full"
      >
        {[4, 54, 104].map((y) => (
          <path key={y} d={'M3 ' + y + 'h594'} stroke="currentColor" opacity=".15" />
        ))}
        {metrics.map((metric, i) => (
          <g key={metric} fill={i ? '#d97706' : '#0284c7'}>
            {points.map((r) => {
              const v = r.payload.sample?.[metric]
              const age = Math.max(0, now - Date.parse(r.observed_at))
              return v == null ? null : (
                <circle
                  key={r.observed_at}
                  cx={597 - (age / windowMs) * 594}
                  cy={104 - (v / scale) * 100}
                  r={2.6}
                >
                  <title>
                    {formatDateTime(r.observed_at)} {labels[i]} {fmt(v)}
                  </title>
                </circle>
              )
            })}
          </g>
        ))}
      </svg>
      {metrics.map((metric, i) => {
        const v = points[0]?.payload.sample?.[metric]
        return (
          <span key={metric} className="mr-4">
            <span className={i ? 'text-amber-600' : 'text-sky-600'}>●</span> {labels[i]}{' '}
            {v == null ? 'unavailable' : fmt(v)}
          </span>
        )
      })}
    </figure>
  )
}

function History({ url }: { url: string }) {
  const q = usePreview<{ observed_at: string; payload: Observed }[]>(url, 60000)
  if (q.isError) return <Failure error={q.error} retry={() => void q.refetch()} />
  if (!q.data) return <p>Loading history…</p>
  const rows = q.data
  return (
    <div className="bg-elevated p-3 text-xs">
      <Trend rows={rows} now={q.dataUpdatedAt} />
      <Trend rows={rows} now={q.dataUpdatedAt} traffic />
      <details>
        <summary className="cursor-pointer py-2">
          Seven-day report · {rows.length} observations
        </summary>
        <div className="max-h-56 overflow-auto">
          {rows.map(({ observed_at, payload: p }) => (
            <p key={observed_at}>
              {formatDateTime(observed_at)} · {p.status} · CPU {p.sample?.cpu_percent ?? '—'}% · RAM{' '}
              {p.sample?.memory_percent ?? '—'}% · RX {p.sample?.rx_bps ?? '—'} / TX{' '}
              {p.sample?.tx_bps ?? '—'} bps
            </p>
          ))}
        </div>
      </details>
    </div>
  )
}

function Monitor({ base }: { base: string }) {
  const q = usePreview<Snapshot>(base + '/monitor', 60000)
  const [id, setId] = useState('')
  if (q.isError && !q.data) return <Failure error={q.error} retry={() => void q.refetch()} />
  if (!q.data) return <p>Loading monitoring data…</p>
  if (!q.data.enabled)
    return (
      <p>Preview only. Set monitor to true in the site binding to start five-minute polling.</p>
    )
  const { devices, synced, health } = q.data
  const names = new Map(devices.map((d) => [d.identity.source_id, d.name]))
  const stale = !synced || q.dataUpdatedAt - Date.parse(synced) > 600000 || !!health?.payload.error
  const offline = devices.filter((d) => d.status === 'offline').length
  return (
    <section className="text-sm">
      {q.isError && <Failure error={q.error} retry={() => void q.refetch()} />}
      {health?.payload.error && (
        <p role="alert" className="text-error">
          {health.payload.error}
        </p>
      )}
      <p>
        {!synced
          ? 'Waiting for first successful sync'
          : (stale ? 'Stale snapshot · ' : 'Last sync · ') + formatDateTime(synced)}
      </p>
      {synced && (
        <p className={offline || stale ? 'text-warning' : ''}>
          {devices.length} devices · {offline} offline ·{' '}
          {devices.filter((d) => d.gaps.length).length} partial
        </p>
      )}
      {devices.some((d) => d.parent) && (
        <section aria-label="Uplink topology" className="my-3 rounded bg-elevated p-3 text-xs">
          <strong>Uplink topology</strong>
          {devices
            .filter((d) => d.parent)
            .map((d) => (
              <p key={d.identity.source_id} className="mt-1 break-words">
                {names.get(d.parent!) ?? 'External uplink'} → {d.name}
              </p>
            ))}
        </section>
      )}
      {devices.map((d) => (
        <div key={d.identity.source_id} className="border-b border-border-default">
          <button
            className="w-full text-left py-2 break-words"
            aria-expanded={id === d.identity.source_id}
            onClick={() => setId(id === d.identity.source_id ? '' : d.identity.source_id)}
          >
            <strong>{d.name}</strong> · {d.status} · {d.address} · {d.model} {d.firmware}
            <span className="block text-xs">
              Uplink · {d.parent ? names.get(d.parent) || d.parent : '—'}{' '}
              {d.gaps.length > 0 && ' · Missing ' + d.gaps.join(', ')}
            </span>
          </button>
          {id === d.identity.source_id && <History url={base + '/devices/' + id + '/history'} />}
        </div>
      ))}
    </section>
  )
}

function Sources({ base, siteId, close }: { base: string; siteId?: string; close?: () => void }) {
  const admin = useAuth((state) => state.user?.role === 'super_admin')
  const [failed, setFailed] = useState('')
  const cache = useQueryClient()
  const query = usePreview<Source[]>(base)
  const [view, setView] = useState('Inventory')
  const [id, setId] = useState(siteId ?? '')
  if (query.isError) return <Failure error={query.error} retry={() => void query.refetch()} />
  if (!query.data) return <p role="status">Loading sites…</p>
  const selected = query.data.find((s) => s.id === id && s.managed && s.provider === 'unifi')
  const setup = admin && (!id || selected) && (
    <UniFiSetup
      key={base + id + String(selected?.local)}
      existing={selected}
      base={base}
      done={(uid) => {
        setId(uid)
        setView('Inventory')
        void cache.invalidateQueries({ queryKey: ['integration-preview'] })
        void cache.invalidateQueries({ queryKey: ['integration-health'] })
      }}
    />
  )
  const sites = query.data.filter((s) => s.provider !== 'proxmox')
  if (!sites.length)
    return (
      <div className="space-y-3">
        {setup}
        <p className="text-sm text-text-secondary">
          No UniFi sites are configured for this organization.{' '}
          {admin
            ? 'Connect a local controller or Site Manager above.'
            : 'Ask a super admin to connect a site.'}
        </p>
      </div>
    )
  return (
    <div className="space-y-3">
      {siteId ? (
        <p className="font-medium">{sites.find(site => site.id === id)?.label ?? 'Site unavailable'}</p>
      ) : (
        <label className="block text-xs">
          UniFi Network site
          <NativeSelect
            className="mt-1 block w-full rounded-[var(--radius-control)] border border-border-default bg-panel p-2 text-sm"
            value={id}
            onChange={(e) => { setId(e.target.value); setView('Inventory'); setFailed('') }}
          >
            <option value="">Select a site or add another</option>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
                {s.local === undefined ? '' : s.local ? ' · Local Network' : ' · Site Manager'}
              </option>
            ))}
          </NativeSelect>
        </label>
      )}
      {!id && setup}
      {id && (
        <div key={id}>
          {admin && selected && (
            <details className="mb-3 border-b border-border-default pb-3 text-sm">
              <summary className="cursor-pointer font-medium">Connection settings</summary>
              <div className="mt-3 space-y-3">
                {setup}
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={async () => {
                      if (!await confirmAction('Stop monitoring this site and remove its saved key?', selected.label)) return
                      setFailed('')
                      try {
                        await api.delete(base + '/unifi/' + id)
                        setId('')
                        close?.()
                        void cache.invalidateQueries({ queryKey: ['integration-health'] })
                        void query.refetch()
                      } catch (err) {
                        setFailed(getErrorMessage(err, 'The site was not disconnected.'))
                      }
                    }}
                  >
                    Disconnect site
                  </Button>
                {failed && (
                  <p role="alert" className="text-error">{failed}</p>
                )}
              </div>
            </details>
          )}
          <div className="flex flex-wrap gap-1 mb-3">
            {['Inventory', 'Monitoring', 'Clients', ...(admin ? ['SNMP interfaces'] : [])].map(
              (tab) => (
                <Button
                  key={tab}
                  size="sm"
                  variant={view === tab ? 'default' : 'ghost'}
                  onClick={() => setView(tab)}
                >
                  {tab}
                </Button>
              ),
            )}
          </div>
          {view === 'SNMP interfaces' && admin ? (
            <UniFiPorts
              base={base + '/' + id}
              managed={sites.some((s) => s.id === id && s.managed)}
              finish={() => setView('Inventory')}
            />
          ) : view === 'Inventory' ? (
            <Inventory
              base={base + '/' + id}
              managed={admin && sites.some((s) => s.id === id && s.managed)}
              onPorts={() => setView('SNMP interfaces')}
            />
          ) : view === 'Clients' ? (
            <Connected base={base + '/' + id} />
          ) : (
            <Monitor base={base + '/' + id} />
          )}
        </div>
      )}
    </div>
  )
}

export function IntegrationPreview({
  tenantId,
  label = 'Connected services',
  mode = 'all',
  siteId,
}: {
  tenantId: string
  mode?: 'all' | 'site' | 'connect' | 'checks'
  siteId?: string
  label?: string
}) {
  const [remote, setRemote] = useState(mode === 'checks')
  const [connected, setConnected] = useState<string>()
  const cache = useQueryClient()
  const admin = useAuth(state => state.user?.role === 'super_admin')
  const base = '/api/tenants/' + tenantId
  const connecting = mode === 'connect' && !connected
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size={mode === 'site' || mode === 'all' ? 'sm' : 'default'} variant="secondary"
        onClick={() => { setConnected(undefined); setOpen(true) }}>
        {mode === 'all' && <Cable className="w-3.5 h-3.5" />}
        {label}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-3xl max-h-[90dvh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{mode === 'site' || connected ? 'UniFi Network' : label}</DialogTitle>
            <DialogDescription className={mode === 'all' ? '' : 'sr-only'}>
              {remote ? 'Review remote service checks.' : 'Connect a site or choose devices to monitor.'}
            </DialogDescription>
          </DialogHeader>
          {mode === 'all' && (
            <div className="flex gap-2">
              <Button variant="secondary" aria-pressed={!remote} onClick={() => setRemote(false)}>UniFi</Button>
              <Button variant="secondary" aria-pressed={remote} onClick={() => setRemote(true)}>Remote checks</Button>
            </div>
          )}
          {open && (remote ? <Services base={base} /> : connecting ? (
            admin && <UniFiSetup base={base + '/integrations'} cancel={() => setOpen(false)}
              done={id => {
                void cache.invalidateQueries({ queryKey: ['integration-preview'] })
                void cache.invalidateQueries({ queryKey: ['integration-health'] })
                setConnected(id)
              }} />
          ) : (
            <Sources base={base + '/integrations'} siteId={connected ?? siteId}
              close={mode === 'all' ? undefined : () => setOpen(false)} />
          ))}
        </DialogContent>
      </Dialog>
    </>
  )
}
