import { formatBps } from '@/lib/formatBps'
import { useQuery } from '@tanstack/react-query'
import { metricsApi, type InterfaceMetricPoint } from '@/lib/api'
import { LoadingText } from '@/components/ui/skeleton'

interface InterfaceGaugesProps {
  tenantId: string
  deviceId: string
  active: boolean
}

function trend(now: number | null, prior?: number | null) {
  if (now == null || prior == null) return ''
  return now > prior ? ' ↑' : now < prior ? ' ↓' : ' →'
}

export function InterfaceGauges({
  tenantId,
  deviceId,
  active,
}: InterfaceGaugesProps) {
  // Fetch the list of interfaces
  const {
    data: interfaces,
    isLoading: loadingList,
    isError: listError,
  } = useQuery({
    queryKey: ['interfaces-list', tenantId, deviceId],
    queryFn: () => metricsApi.interfaceList(tenantId, deviceId),
    enabled: active,
  })

  // Fetch latest interface metrics (last 5 minutes)
  const {
    data: metricsData,
    isLoading,
    isError,
  } = useQuery({
    queryKey: ['interface-gauges', tenantId, deviceId],
    queryFn: () => {
      const now = Date.now()
      return metricsApi.interfaces(
        tenantId,
        deviceId,
        new Date(now - 300_000).toISOString(),
        new Date(now).toISOString(),
      )
    },
    refetchInterval: active ? 15_000 : false,
    enabled: active,
  })

  if (loadingList || isLoading) {
    return (
      <div className="py-8 text-center">
        <LoadingText />
      </div>
    )
  }

  if (isError || listError) {
    return <p role="alert">Could not load interface readings.</p>
  }

  if (!interfaces || interfaces.length === 0) {
    return (
      <div className="rounded-lg border border-border bg-panel p-6 text-center text-sm text-text-muted">
        No interface data available.
      </div>
    )
  }

  const previous = new Map<string, InterfaceMetricPoint>()
  const latest = new Map<string, InterfaceMetricPoint>()
  for (const point of metricsData ?? []) {
    const prior = latest.get(point.interface)
    if (!prior || point.bucket > prior.bucket) {
      if (prior) previous.set(point.interface, prior)
      latest.set(point.interface, point)
    } else if (
      point.bucket < prior.bucket &&
      point.bucket > (previous.get(point.interface)?.bucket ?? '')
    ) {
      previous.set(point.interface, point)
    }
  }

  const missing: string[] = []

  const rows = interfaces.map((name) => {
    const point = latest.get(name)
    const rx = point?.avg_rx_bps ?? point?.max_rx_bps ?? null
    const tx = point?.avg_tx_bps ?? point?.max_tx_bps ?? null
    if (rx == null && tx == null) {
      missing.push(name)
      return null
    }
    const prior = previous.get(name)
    return (
      <div
        key={name}
        className="grid grid-cols-[minmax(0,2fr)_1fr_1fr] gap-3 tabular-nums [overflow-wrap:anywhere]"
      >
        <span>{point?.label ? point.label + ' · ' + name : name}</span>
        <span>
          RX {rx == null ? '—' : formatBps(rx)}
          {trend(rx, prior?.avg_rx_bps ?? prior?.max_rx_bps)}
        </span>
        <span>
          TX {tx == null ? '—' : formatBps(tx)}
          {trend(tx, prior?.avg_tx_bps ?? prior?.max_tx_bps)}
        </span>
      </div>
    )
  })

  return (
    <div className="space-y-2">
      {rows}
      {missing.length > 0 && (
        <details className="text-xs text-text-muted">
          <summary className="cursor-pointer">
            {missing.length} without readings in the last 5 minutes
          </summary>
          <p className="mt-2 [overflow-wrap:anywhere]">{missing.join(', ')}</p>
        </details>
      )}
    </div>
  )
}
