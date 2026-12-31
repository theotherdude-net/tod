import { formatDateTime, formatUptime } from '@/lib/utils'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { Readiness } from './Readiness'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { Button } from '@/components/ui/button'
import { getErrorMessage } from '@/lib/errors'
import { api } from '@/lib/api'
import { isSuperAdmin, useAuth } from '@/lib/auth'

const views = {
  services: 'Infrastructure',
  api: 'API overview',
  poller: 'Poller status',
}
type View = keyof typeof views
const card = 'min-w-0 rounded-lg border border-border bg-panel p-5'
type Series = { name: string; points: [number, number | null][] }
type Tunnel = {
  name: string
  state: 'connected' | 'stale' | 'waiting' | 'starting' | 'unavailable'
  age: number | null
  attempts: number | null
}
type Health = {
  tunnels?: Tunnel[] | null
  status: 'disabled' | 'unavailable' | 'ready'
  end: number
  step: number
  panels: Record<string, Series[] | null>
}
type Metric = [key: string, title: string, unit?: string]
const requests: Metric = ['requests', 'API requests', '/s']
const polls: Metric = ['polls', 'Polls', '/s']
const layout: Record<View, { summary: Metric[]; charts: Metric[] }> = {
  services: {
    summary: [['apiUp', 'API target'], ['pollerUp', 'Poller target'], requests, polls],
    charts: [
      ['availability', 'Scrape availability'],
      ['serverErrors', 'Server errors · 5xx', '/s'],
    ],
  },
  api: {
    summary: [
      requests,
      ['inFlight', 'In progress'],
      ['p50', 'Median response', 's'],
      ['p95', 'P95 response', 's'],
    ],
    charts: [
      ['p99', 'P99 response', 's'],
      ['errors', 'HTTP errors by code', '/s'],
      ['codes', 'Status codes · last hour'],
      ['endpoints', 'Top endpoints · last hour'],
    ],
  },
  poller: {
    summary: [
      ['devices', 'Active devices'],
      ['success', 'Poll success', '%'],
      polls,
      ['connections', 'Connection errors', '/s'],
    ],
    charts: [
      ['duration', 'Mean poll duration', 's'],
      ['outcomes', 'Polls by status', '/s'],
      ['publications', 'NATS publications', '/s'],
      ['locks', 'Redis lock operations', '/s'],
      ['distribution', 'Polls completed within each limit · rolling 5 min'],
    ],
  },
}
const colors = [
  'accent',
  'chart-2',
  'chart-5',
  'chart-6',
  'success',
  'warning',
  'info',
  'error',
].map((c) => 'hsl(var(--tod-' + c + '))')
const number = new Intl.NumberFormat(undefined, {
  maximumSignificantDigits: 4,
})
function stamp(time: number, date: boolean) {
  return new Date(time * 1000).toLocaleString(undefined, {
    month: date ? 'short' : undefined,
    day: date ? 'numeric' : undefined,
    hourCycle: 'h23', hour: '2-digit',
    minute: '2-digit',
  })
}

function Panel({
  metric,
  data,
  compact = false,
}: {
  metric: Metric
  data: Health
  compact?: boolean
}) {
  const [key, title, unit = ''] = metric
  const series = data.panels[key]
  const binary = key.endsWith('Up') || key === 'availability'
  const format = (v: number) => (binary ? (v === 1 ? 'Up' : 'Down') : number.format(v) + unit)
  const header = <h2 className="text-sm font-medium text-text-secondary">{title}</h2>
  if (!series?.some((s) => s.points.some(([, value]) => value !== null))) {
    return (
      <div className={card}>
        {header}
        <p className="mt-4 text-sm text-text-muted">
          {series ? 'No samples' : 'Query unavailable'}
        </p>
      </div>
    )
  }
  if (key === 'codes' || key === 'endpoints') {
    return (
      <div className={card}>
        {header}
        <table className="mt-3 w-full text-xs">
          <thead>
            <tr className="text-text-muted">
              <th className="text-left">{key === 'codes' ? 'Status' : 'Endpoint'}</th>
              <th className="text-right">Requests</th>
            </tr>
          </thead>
          <tbody>
            {series.map((s) => (
              <tr key={s.name} className="border-t border-border-subtle">
                <td className="break-all py-2 font-mono">{s.name}</td>
                <td className="text-right tabular-nums">
                  {s.points[0]?.[1] == null ? '—' : Math.round(s.points[0][1]).toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  // Keep missing scrapes as gaps and never present a stale point as current.
  const rows = Array.from(
    { length: 121 },
    (_, i): Record<string, number | null> => ({
      time: data.end - (120 - i) * data.step,
    }),
  )
  series.forEach((s, i) =>
    s.points.forEach(([t, v]) => {
      const row = rows[120 - (data.end - t) / data.step]
      if (row) row['v' + i] = v
    }),
  )
  const current = rows[120].v0
  const names = series.map((s) =>
    key === 'distribution' ? (s.name === '+Inf' ? 'All' : '≤ ' + s.name + 's') : s.name || title,
  )
  return (
    <div className={card}>
      {header}
      {compact && (
        <p
          className={
            'mt-1 text-2xl font-semibold tabular-nums ' +
            (binary && current != null ? (current ? 'text-success' : 'text-error') : '')
          }
        >
          {current == null ? '—' : format(current)}
        </p>
      )}
      <div className={compact ? 'mt-2 h-14' : 'mt-4 h-48'}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ left: 1, right: 4, top: 5, bottom: 2 }}>
            {!compact && <CartesianGrid stroke="hsl(var(--tod-border-subtle))" vertical={false} />}
            <XAxis
              dataKey="time"
              hide={compact}
              minTickGap={24}
              tickFormatter={(t) => stamp(t, data.step >= 720)}
              tick={{ fontSize: 11, fill: 'hsl(var(--tod-text-muted))' }}
              tickLine={false}
              axisLine={false}
            />
            <YAxis
              hide={compact}
              domain={binary ? [0, 1] : [0, 'auto']}
              ticks={binary ? [0, 1] : undefined}
              tickFormatter={format}
              tick={{ fontSize: 11, fill: 'hsl(var(--tod-text-muted))' }}
              width={66}
              axisLine={false}
              tickLine={false}
            />
            <Tooltip
              labelFormatter={(t) => stamp(Number(t), true)}
              formatter={(v) => format(Number(v))}
              contentStyle={{
                background: 'hsl(var(--tod-panel))',
                borderColor: 'hsl(var(--tod-border-default))',
                fontSize: 12,
              }}
            />
            {names.map((name, i) => (
              <Line
                key={i}
                name={name}
                dataKey={'v' + i}
                type={binary ? 'stepAfter' : 'linear'}
                stroke={colors[i % colors.length]}
                strokeWidth={2}
                strokeDasharray={i >= colors.length ? '4 3' : undefined}
                dot={false}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      {!compact && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-secondary">
          {names.map((name, i) => (
            <span key={i}>
              <span style={{ color: colors[i % colors.length] }}>● </span>
              {name}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

export function SystemHealth() {
  const { user } = useAuth()
  return (
    <>
      <PageHeader>System health</PageHeader>
      {isSuperAdmin(user) ? <HealthDashboard />
        : <p role="alert" className="mt-2 text-text-secondary">System health requires a super admin account.</p>}
    </>
  )
}

const tunnelLabels = {
  connected: 'Recent handshake',
  stale: 'Stale handshake',
  waiting: 'Waiting for peer',
  starting: 'Starting',
  unavailable: 'Status unavailable',
}

function TunnelHealth({ peers }: { peers: Tunnel[] | null }) {
  return (
    <section className={card + ' space-y-3'}>
      <h2 className="text-base font-semibold">WireGuard tunnels</h2>
      {!peers ? (
        <p className="text-sm text-text-muted">Tunnel status unavailable</p>
      ) : (
        <ul className="divide-y divide-border-subtle">
          {peers.map((peer, index) => (
            <li className="grid gap-1 py-2 text-sm sm:grid-cols-2 lg:grid-cols-4" key={index}>
              <span className="break-words font-medium">{peer.name}</span>
              <span className={peer.state === 'connected' ? 'text-success' : 'text-warning'}>
                {tunnelLabels[peer.state]}
              </span>
              <span>Handshake age {peer.age === null ? '—' : peer.age < 60 ? peer.age + 's' : formatUptime(peer.age)}</span>
              <span>Recovery attempts {peer.attempts ?? '—'}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-text-secondary">
        Attempts since WireGuard started. A recent handshake confirms peer contact. Check the device
        list for polling results.
      </p>
    </section>
  )
}

function HealthDashboard() {
  const [checks, setChecks] = useState(false)
  const [view, setView] = useState<View>('services')
  const [window, setWindow] = useState('1h')
  const { data, isFetching, isError, error, refetch } = useQuery({
    enabled: !checks,
    queryKey: ['system-health', view, window],
    queryFn: ({ signal }) =>
      api
        .get<Health>('/api/system-health', {
          params: { view, window },
          signal,
          timeout: 10000,
        })
        .then((r) => r.data),
    refetchInterval: 30000,
    retry: false,
    gcTime: 0,
  })
  return (
    <div className="space-y-5 text-sm">
      <p className="mt-2 text-base text-text-secondary">
        How TOD itself is doing, for every organization.
        {!checks && data?.status === 'ready' && ' As of ' + formatDateTime(data.end * 1000) + '.'}
      </p>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="System health views" className="place-tabs !mb-0">
          {(Object.keys(views) as View[]).map((k) => (
            <button type="button" aria-pressed={!checks && view === k} key={k} onClick={() => { setChecks(false); setView(k) }}>
              {views[k]}
            </button>
          ))}
          <button type="button" aria-pressed={checks} onClick={() => setChecks(true)}>Checks &amp; diagnostics</button>
        </div>
        {!checks && (
          <div className="flex items-center gap-2">
            <NativeSelect aria-label="Time range" value={window} onChange={(e) => setWindow(e.target.value)}>
              <option value="1h">Last hour</option>
              <option value="6h">Last 6 hours</option>
              <option value="24h">Last 24 hours</option>
              <option value="7d">Last 7 days</option>
            </NativeSelect>
            <Button size="sm" variant="secondary" disabled={isFetching} onClick={() => void refetch()}>Refresh</Button>
          </div>
        )}
      </div>
      {!checks && isError && (
        <p role="alert">
          {getErrorMessage(error, 'Metrics did not load.')}{data && ' Showing the last answer.'}
        </p>
      )}
      {!checks && view === 'services' && data?.tunnels !== undefined && (
        <TunnelHealth peers={data.tunnels} />
      )}
      {checks ? (
        <Readiness />
      ) : data?.status === 'unavailable' ? (
        <p role="alert">Metrics unavailable. Check the API connection to Prometheus and try again.</p>
      ) : !data ? (
        !isError && <p role="status" className="text-text-secondary">Loading metrics…</p>
      ) : data.status === 'disabled' ? (
        <section className={card + ' space-y-2'}>
          <h2 className="text-base font-semibold">Monitoring is off</h2>
          <p className="text-text-secondary">
            Enable the Prometheus overlay and recreate the API service to collect system metrics.
          </p>
          <a
            className="text-accent hover:underline"
            href="https://theotherdude.net/docs.html#optional-monitoring"
          >
            Monitoring setup
          </a>
        </section>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {layout[view].summary.map((m) => (
              <Panel key={m[0]} metric={m} data={data} compact />
            ))}
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            {layout[view].charts.map((m) => (
              <Panel key={m[0]} metric={m} data={data} />
            ))}
          </div>
          <p className="text-text-secondary">
            Rates use rolling five-minute windows.{' '}
            {view === 'poller' ? 'Success excludes skipped polls. ' : ''}A dash means no current
            sample.
          </p>
        </>
      )}
    </div>
  )
}
