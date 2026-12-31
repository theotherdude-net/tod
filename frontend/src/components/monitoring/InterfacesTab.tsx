import { NativeSelect } from '@/components/ui/native-select'
import {useTrafficThreshold,activeNames} from '@/components/monitoring/TrafficThreshold'
import { UniFiInterfaces } from '@/components/monitoring/UniFiInterfaces'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { metricsApi } from '@/lib/api'
import { TimeRangeSelector, getTimeRange, shouldAutoRefresh } from './TimeRangeSelector'
import { TrafficChart } from './TrafficChart'
import { LinkHealth } from './LinkHealth'
import { linkHealthApi } from '@/lib/linkHealthApi'

interface InterfacesTabProps {
  tenantId: string
  deviceId: string
  active?: boolean
}

export function InterfacesTab({ tenantId, deviceId, active = true }: InterfacesTabProps) {
  const [timeRange, setTimeRange] = useState('6h')
  const [selectedInterface, setSelectedInterface] = useState<string | null>(null)
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')

  const { data: interfaces } = useQuery({
    queryKey: ['metrics', 'interface-list', deviceId],
    queryFn: () => metricsApi.interfaceList(tenantId, deviceId),
    enabled: active,
  })

  // The same answer the link health table shows. It can name interfaces that have no traffic samples.
  const { data: health } = useQuery({
    queryKey: ['link-health', tenantId, deviceId],
    queryFn: () => linkHealthApi.get(tenantId, deviceId),
    enabled: active,
  })

  const { data: trafficData, isLoading } = useQuery({
    queryKey: [
      'metrics',
      'traffic',
      deviceId,
      timeRange,
      selectedInterface,
      customStart,
      customEnd,
    ],
    queryFn: () => {
      const { start, end } = getTimeRange(timeRange, customStart, customEnd)
      return metricsApi.interfaces(tenantId, deviceId, start, end, selectedInterface ?? undefined)
    },
    refetchInterval: shouldAutoRefresh(timeRange),
    enabled: active,
  })

  const handleCustomRangeChange = (start: string, end: string) => {
    setCustomStart(start)
    setCustomEnd(end)
  }

  // Group traffic data by interface name
  const byInterface = new Map<string, typeof trafficData>()
  if (trafficData) {
    for (const point of trafficData) {
      const key = point.interface
      if (!byInterface.has(key)) byInterface.set(key, [])
      byInterface.get(key)!.push(point)
    }
  }

  const display=(name:string)=>{const label=byInterface.get(name)?.[0]?.label;return label?label+' · '+name:name}
  const {minimum,control}=useTrafficThreshold()
  const interfaceNames = selectedInterface ? [selectedInterface] : [...activeNames(trafficData??[],minimum)]
  const hidden=selectedInterface?0:byInterface.size-interfaceNames.length

  return (
    <div className="space-y-3">
      {active && interfaces?.includes('UniFi uplink') && (
        <UniFiInterfaces
          tenantId={tenantId}
          deviceId={deviceId}
          onSelectInterface={setSelectedInterface}
          expanded
        />
      )}
      <LinkHealth tenantId={tenantId} deviceId={deviceId} active={active} names={interfaces} />
      {/* Controls row */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 grow basis-auto">
          <TimeRangeSelector
            value={timeRange}
            onChange={setTimeRange}
            customStart={customStart}
            customEnd={customEnd}
            onCustomRangeChange={handleCustomRangeChange}
          />
        </div>

        {!selectedInterface && control}
        {hidden>0 && <span className="text-xs text-text-muted">{hidden} below threshold or without rates. Choose Show all to view.</span>}
        {interfaces && interfaces.length > 0 && (
          <div className="flex min-w-0 max-w-full items-center gap-2">
            <span className="text-xs text-text-muted">Interface</span>
            <NativeSelect
              value={selectedInterface ?? ''}
              onChange={(e) => setSelectedInterface(e.target.value || null)}
              aria-label="Interface"
              className="min-w-0 max-w-full text-xs rounded border border-border bg-panel text-text-primary px-2 py-1"
            >
              <option value="">All interfaces</option>
              {interfaces.map((iface) => (
                <option key={iface} value={iface}>
                  {display(iface)}
                </option>
              ))}
            </NativeSelect>
          </div>
        )}
      </div>

      {/* Charts */}
      {isLoading ? (
        <div className="py-8 text-center">
          <span className="text-[9px] text-text-muted">Loading&hellip;</span>
        </div>
      ) : !trafficData || trafficData.length === 0 ? (
        <div className="rounded-lg border border-border bg-panel p-8 text-center text-sm text-text-muted">
          {health?.items.length
            ? 'No traffic samples for this device in the selected time range.'
            : interfaces && interfaces.length === 0
              ? 'No interfaces discovered for this device.'
              : 'No traffic data available for the selected time range.'}
        </div>
      ) : (
        <div className={interfaceNames.length === 4
          ? 'grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(28rem,34%)),1fr))] items-start gap-3'
          : 'grid grid-cols-[repeat(auto-fit,minmax(min(100%,28rem),1fr))] items-start gap-3'}>
          {interfaceNames.map((ifaceName) => {
            const ifaceData = byInterface.get(ifaceName) ?? []
            return (
              <div key={ifaceName} className="min-w-0 rounded-lg border border-border bg-panel p-3 [overflow-wrap:anywhere]">
                <TrafficChart data={ifaceData} interfaceName={display(ifaceName)} />
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
