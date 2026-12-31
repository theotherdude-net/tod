import {
  ResponsiveContainer,
  AreaChart,
  ReferenceLine,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from 'recharts'
import type { HealthMetricPoint } from '@/lib/api'

interface HealthChartProps {
  data: HealthMetricPoint[]
  metric: 'avg_cpu' | 'avg_mem_pct' | 'avg_disk_pct' | 'avg_temp'
  label: string
  color: string
  unit: string // "%" or "C"
  thresholds?: number[]
  maxY?: number // 100 for percentages
}

function formatBucket(bucket: string): string {
  const d = new Date(bucket)
  const hh = String(d.getHours()).padStart(2, '0')
  const min = String(d.getMinutes()).padStart(2, '0')
  return `${hh}:${min}`
}

function CustomTooltip({
  active,
  payload,
  label,
  unit,
}: { active?: boolean; payload?: Array<{ value?: number }>; label?: string; unit: string }) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded border border-border bg-panel px-2 py-1.5 text-xs text-text-primary">
      <div className="mb-1 text-text-muted">{label}</div>
      <div>
        {payload[0].value == null ? '—' : payload[0].value.toFixed(1) + unit}
      </div>
    </div>
  )
}

export function HealthChart({ data, metric, label, color, unit, maxY, thresholds = [] }: HealthChartProps) {
  if(!data.some(d=>d[metric]!=null))return <p className="text-sm text-text-muted">{label} unavailable</p>
  const gradId = `hc-grad-${metric}`
  const latest = data.filter((d) => d[metric] != null).at(-1)?.[metric]

  const chartData = data.map((point) => ({
    bucket: formatBucket(point.bucket),
    value: point[metric],
  }))

  const domain: [number | string, number | string] = maxY !== undefined ? [0, maxY] : ['auto', 'auto']

  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <span className="text-text-secondary">{label}</span>
        <span className="text-xl font-semibold tabular-nums">{Math.round(Number(latest))}{unit}</span>
      </div>
      <ResponsiveContainer width="100%" height={160}>
        <AreaChart data={chartData} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.2} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="hsl(var(--border-subtle))" />
          <XAxis
            dataKey="bucket"
            tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
            axisLine={false}
            tickLine={false}
            interval="preserveStartEnd"
          />
          <YAxis
            domain={domain}
            tickFormatter={(v: number) => `${v}${unit}`}
            tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
            axisLine={false}
            tickLine={false}
            width={40}
          />
          <Tooltip content={<CustomTooltip unit={unit} />} />
          {thresholds.map(value => (
            <ReferenceLine key={value} y={value} ifOverflow="extendDomain"
              stroke="hsl(var(--warning))" strokeDasharray="5 4" />
          ))}
          <Area
            type="linear"
            dataKey="value"
            stroke={color}
            strokeWidth={2}
            fill={`url(#${gradId})`}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
