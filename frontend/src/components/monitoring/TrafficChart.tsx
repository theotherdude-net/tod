import { hourlySeries } from './hourlyBuckets'
import { useId } from 'react'
import { formatBps } from '@/lib/formatBps'
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from 'recharts'
import type { InterfaceMetricPoint } from '@/lib/api'

interface TrafficChartProps {
  data: InterfaceMetricPoint[]
  hourEnding?: number
  interfaceName: string
}

function formatBucket(bucket: string | number, useDate: boolean): string {
  const d = new Date(bucket)
  if (useDate) {
    const mm = String(d.getMonth() + 1).padStart(2, '0')
    const dd = String(d.getDate()).padStart(2, '0')
    return `${mm}/${dd}`
  }
  const hh = String(d.getHours()).padStart(2, '0')
  const min = String(d.getMinutes()).padStart(2, '0')
  return `${hh}:${min}`
}

function CustomTooltip({
  active,
  payload,
  label,
}: {
  active?: boolean
  payload?: Array<{ value?: number; dataKey?: string; name?: string; color?: string }>
  label?: string | number
}) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded border border-border bg-panel px-2 py-1.5 text-xs text-text-primary">
      <div className="mb-1 text-text-muted">{typeof label === 'number' ? formatBucket(label, false) : label}</div>
      {payload.map((entry) => (
        <div key={entry.dataKey} className="flex items-center gap-2">
          <span style={{ color: entry.color }}>&#9632;</span>
          <span>{entry.name === 'avg_rx_bps' ? 'RX' : 'TX'}</span>
          <span className="ml-auto pl-4">{entry.value == null ? '—' : formatBps(entry.value)}</span>
        </div>
      ))}
    </div>
  )
}

export function TrafficChart({ data, interfaceName, hourEnding }: TrafficChartProps) {
  const inline = !!hourEnding
  const gradientId = useId()
  const measured = data.reduce(
    (count, d) => count + Number(d.avg_rx_bps != null || d.avg_tx_bps != null), 0,
  )
  if (!measured)
    return <p className="text-sm text-text-muted">{interfaceName} · No traffic rates reported.</p>
  // Determine if we should show dates vs times based on data span
  const useDate =
    data.length >= 2
      ? new Date(data[data.length - 1].bucket).getTime() - new Date(data[0].bucket).getTime() >
        2 * 24 * 60 * 60 * 1000
      : false

  // The workspace requests the last hour in one-minute buckets.
  const series = hourEnding ? hourlySeries(data, hourEnding) : data
  const chartData = series.map((point) => ({
    bucket: inline ? Date.parse(point.bucket) : formatBucket(point.bucket, useDate),
    avg_rx_bps: point.avg_rx_bps,
    avg_tx_bps: point.avg_tx_bps,
  }))

  // A line needs two neighbors. Mark a value that has none, and every one when there are few.
  const alone = (key: 'avg_rx_bps' | 'avg_tx_bps') =>
    function Dot({ cx, cy, index = 0 }: { cx?: number; cy?: number; index?: number }) {
      const near = [chartData[index - 1], chartData[index + 1]].some((p) => p?.[key] != null)
      if (cx == null || cy == null || chartData[index]?.[key] == null || (near && measured > 12)) return null
      return <circle cx={cx} cy={cy} r={2.2} fill={key === 'avg_rx_bps' ? 'hsl(var(--accent))' : 'hsl(var(--chart-3))'} />
    }
  const rxDot = alone('avg_rx_bps')
  const txDot = alone('avg_tx_bps')

  return (
    <div>
      {!inline && <div className="mb-1 text-xs text-text-muted">{interfaceName}</div>}
      <ResponsiveContainer width="100%" height={200}>
        <AreaChart data={chartData} margin={{ top: 14, right: 8, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id={`rx-grad-${gradientId}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="hsl(var(--accent))" stopOpacity={0.2} />
              <stop offset="100%" stopColor="hsl(var(--accent))" stopOpacity={0} />
            </linearGradient>
            <linearGradient id={`tx-grad-${gradientId}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="hsl(var(--chart-3))" stopOpacity={0.2} />
              <stop offset="100%" stopColor="hsl(var(--chart-3))" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="hsl(var(--border-subtle))" />
          <XAxis
            dataKey="bucket"
            type={inline ? 'number' : 'category'}
            domain={inline ? ['dataMin', 'dataMax'] : undefined}
            tickFormatter={inline ? (t: number) => formatBucket(t, false) : undefined}
            tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
            axisLine={false}
            tickLine={false}
            interval="preserveStartEnd"
          />
          <YAxis
            tickFormatter={formatBps}
            tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
            axisLine={false}
            tickLine={false}
            width={88}
          />
          <Tooltip content={<CustomTooltip />} />
          <Area
            type="linear"
            dataKey="avg_rx_bps"
            name="avg_rx_bps"
            stroke="hsl(var(--accent))"
            isAnimationActive={false}
            dot={rxDot}
            strokeWidth={2}
            fill={`url(#rx-grad-${gradientId})`}
          />
          <Area
            type="linear"
            strokeDasharray="6 3"
            dataKey="avg_tx_bps"
            name="avg_tx_bps"
            stroke="hsl(var(--chart-3))"
            isAnimationActive={false}
            dot={txDot}
            strokeWidth={2}
            fill={`url(#tx-grad-${gradientId})`}
          />
        </AreaChart>
      </ResponsiveContainer>
      {!inline && (
        <div className="mt-1 flex gap-4 text-xs text-text-muted">
          <span>
            <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-accent" />
            RX
          </span>
          <span>
            <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-chart-3" />
            TX
          </span>
        </div>
      )}
    </div>
  )
}
