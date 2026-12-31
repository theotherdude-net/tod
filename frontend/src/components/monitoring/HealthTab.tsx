import { DetailPageSkeleton } from '@/components/ui/page-skeleton'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { alertsApi } from '@/lib/alertsApi'
import { metricsApi } from '@/lib/api'
import { TimeRangeSelector, getTimeRange, shouldAutoRefresh } from './TimeRangeSelector'
import { HealthChart } from './HealthChart'

const series = [
  { rule: 'cpu_load', metric: 'avg_cpu', label: 'CPU Load', unit: '%' },
  { rule: 'memory_used_pct', metric: 'avg_mem_pct', label: 'Memory Usage', unit: '%' },
  { rule: 'disk_used_pct', metric: 'avg_disk_pct', label: 'Disk Usage', unit: '%' },
  { rule: 'temperature', metric: 'avg_temp', label: 'Temperature', unit: '°C' },
] as const

interface HealthTabProps {
  tenantId: string
  deviceId: string
  active?: boolean
}

export function HealthTab({ tenantId, deviceId, active = true }: HealthTabProps) {
  const [timeRange, setTimeRange] = useState('6h')
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['metrics', 'health', tenantId, deviceId, timeRange, customStart, customEnd],
    queryFn: () => {
      const { start, end } = getTimeRange(timeRange, customStart, customEnd)
      return metricsApi.health(tenantId, deviceId, start, end)
    },
    refetchInterval: shouldAutoRefresh(timeRange),
    enabled: active,
  })

  const { data: rules = [] } = useQuery({
    queryKey: ['alert-rules', tenantId],
    queryFn: () => alertsApi.getAlertRules(tenantId),
    enabled: active,
  })
  const handleCustomRangeChange = (start: string, end: string) => {
    setCustomStart(start)
    setCustomEnd(end)
  }

  return (
    <div className="space-y-4">
      <TimeRangeSelector
        value={timeRange}
        onChange={setTimeRange}
        customStart={customStart}
        customEnd={customEnd}
        onCustomRangeChange={handleCustomRangeChange}
      />

      {isLoading ? (
        <DetailPageSkeleton />
      ) : isError ? (
        <p role="alert">Health data unavailable. <button className="underline" onClick={() => refetch()}>Retry</button></p>
      ) : !data || !data.some((point) => series.some(({ metric }) => point[metric] != null)) ? (
        <div className="rounded-lg border border-border bg-panel p-8 text-center text-sm text-text-muted">
          No health metrics data available for the selected time range.
        </div>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,18rem),1fr))] gap-4">
          {series.map(
            ({ rule, metric, label, unit }) => {
              const limits = rules.filter(r => r.enabled && r.metric === rule && !r.group_id && !r.site_id && !r.tag_id &&
                (!r.device_id || r.device_id === deviceId))
              return data.some((point) => point[metric] != null) && (
                <div key={metric} className="min-w-0 rounded-lg border border-border bg-panel p-4">
                  <HealthChart
                    thresholds={[...new Set(limits.map(r => r.threshold))]}
                    data={data}
                    metric={metric}
                    label={label}
                    color="hsl(var(--accent))"
                    unit={unit}
                    maxY={unit === '%' ? 100 : undefined}
                  />
                  {limits.map(r => <p key={r.id} className="text-xs text-text-secondary">
                    {r.name} · {r.operator} {r.threshold}{unit} · {r.duration_polls} checks
                  </p>)}
                </div>
              )
            },
          )}
        </div>
      )}
    </div>
  )
}
