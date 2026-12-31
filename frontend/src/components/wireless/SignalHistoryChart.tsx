import { goodSignal, fairSignal } from './signal-color'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceArea,
} from 'recharts'
import { signalHistoryApi, type SignalHistoryPoint } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { getErrorMessage } from '@/lib/errors'

type Range = '24h' | '7d' | '30d'

interface SignalHistoryChartProps {
  tenantId: string
  deviceId: string
  macAddress: string
}

function formatTimestamp(ts: string, range: Range): string {
  const d = new Date(ts)
  if (range === '24h') {
    return d.toLocaleTimeString([], { hourCycle: 'h23', hour: '2-digit', minute: '2-digit' })
  }
  if (range === '7d') {
    return d.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  }
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export function SignalHistoryChart({ tenantId, deviceId, macAddress }: SignalHistoryChartProps) {
  const [range, setRange] = useState<Range>('7d')

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['signal-history', tenantId, deviceId, macAddress, range],
    queryFn: () => signalHistoryApi.get(tenantId, deviceId, macAddress, range),
  })

  const chartData = (data?.items ?? []).map((pt: SignalHistoryPoint) => ({
    ...pt,
    label: formatTimestamp(pt.timestamp, range),
  }))

  return (
    <div>
      {/* Header with range selector */}
      <div className="flex items-center justify-between mb-2">
        <div role="group" aria-label="Time range" className="place-tabs !mb-0">
          {(['24h', '7d', '30d'] as Range[]).map((r) => (
            <button key={r} type="button" aria-pressed={range === r} onClick={() => setRange(r)}>{r}</button>
          ))}
        </div>
      </div>

      {/* Chart body */}
      {isLoading ? (
        <div className="flex items-center justify-center h-[200px]">
          <p role="status" className="text-sm text-text-secondary">Loading the chart…</p>
        </div>
      ) : isError && !data ? (
        <p role="alert" className="py-4 text-sm">
          {getErrorMessage(error, 'The signal history did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
        </p>
      ) : chartData.length === 0 ? (
        <div className="flex items-center justify-center h-[200px] text-sm text-text-muted">
          No signal readings in this range
        </div>
      ) : (
        <ResponsiveContainer width="100%" height={200}>
          <LineChart data={chartData} margin={{ top: 5, right: 10, left: 5, bottom: 5 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border-default))" />

            {/* Color band reference areas */}
            <ReferenceArea y1={goodSignal} y2={0} fill="hsl(var(--success))" fillOpacity={0.05} />
            <ReferenceArea y1={fairSignal} y2={goodSignal} fill="hsl(var(--warning))" fillOpacity={0.05} />
            <ReferenceArea y1={-100} y2={fairSignal} fill="hsl(var(--error))" fillOpacity={0.05} />

            <XAxis
              dataKey="label"
              tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
              tickLine={false}
              axisLine={{ stroke: 'hsl(var(--border-default))' }}
              interval="preserveStartEnd"
            />
            <YAxis
              domain={['auto', 'auto']}
              tick={{ fontSize: 12, fill: 'hsl(var(--text-muted))' }}
              tickLine={false}
              axisLine={{ stroke: 'hsl(var(--border-default))' }}
              label={{
                value: 'dBm',
                angle: -90,
                position: 'insideLeft',
                style: { fontSize: 12, fill: 'hsl(var(--text-muted))' },
              }}
            />
            <Tooltip
              contentStyle={{
                backgroundColor: 'hsl(var(--panel))',
                border: '1px solid hsl(var(--border-default))',
                borderRadius: '6px',
                fontSize: '12px',
              }}
              labelStyle={{ color: 'hsl(var(--text-muted))' }}
              formatter={(value: number | undefined, name: string | undefined) => {
                const labels: Record<string, string> = {
                  signal_avg: 'Average',
                  signal_min: 'Weakest',
                  signal_max: 'Strongest',
                }
                const label = name != null ? (labels[name] ?? name) : ''
                return [value != null ? `${value} dBm` : '—', label]
              }}
            />
            <Line
              type="linear"
              isAnimationActive={false}
              dataKey="signal_avg"
              stroke="hsl(var(--accent))"
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 3 }}
            />
            <Line
              type="linear"
              isAnimationActive={false}
              dataKey="signal_min"
              stroke="hsl(var(--accent) / .4)"
              strokeWidth={1}
              strokeDasharray="3 3"
              dot={false}
            />
            <Line
              type="linear"
              isAnimationActive={false}
              dataKey="signal_max"
              stroke="hsl(var(--accent) / .4)"
              strokeWidth={1}
              strokeDasharray="3 3"
              dot={false}
            />
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  )
}
