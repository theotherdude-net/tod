import { PageHeader } from '@/components/ui/page-header'
import { useEffect, useMemo } from 'react'
import { useUIStore } from '@/lib/store'
import { useQuery } from '@tanstack/react-query'
import { metricsApi } from '@/lib/api'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { Button } from '@/components/ui/button'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import { FleetMap } from './FleetMap'

export function MapPage() {
  const { user } = useAuth()
  const superAdmin = isSuperAdmin(user)
  const selected = useUIStore(s => s.selectedTenantId)
  const tenantId = superAdmin ? selected : user?.tenant_id
  const { data: devices = [], isLoading: devicesLoading, error: devicesError, refetch } = useQuery({
    queryKey: ['fleet-map', tenantId || 'all'],
    queryFn: () => tenantId ? metricsApi.fleetSummary(tenantId) : metricsApi.fleetSummaryAll(),
    refetchOnWindowFocus: false,
    retry: false,
    enabled: superAdmin || !!tenantId,
  })
  const totalDevices = devices.length
  const mappedDevices = useMemo(
    () => devices.filter(d => d.latitude != null && d.longitude != null),
    [devices],
  )

  const { data: live, isError, isPaused, dataUpdatedAt } = useQuery({
    queryKey: ['map-status', tenantId || 'all'],
    queryFn: ({ signal }) => metricsApi.mapStatus(tenantId, signal),
    enabled: mappedDevices.length > 0,
    refetchInterval: 3000,
    retry: false,
    gcTime: 0,
  })
  const changed = live != null && live.mapped !== mappedDevices.length
  useEffect(() => {
    if (changed && !isError) void refetch({ cancelRefetch: false })
  }, [changed, dataUpdatedAt, isError, refetch])

  const missing = totalDevices - mappedDevices.length
  const how = 'Give a device or its site a latitude and longitude to place it.'
  return (
    <>
      <PageHeader>Map</PageHeader>
      {devicesError && !totalDevices ? (
        <p role="alert" className="mt-4">
          {getErrorMessage(devicesError, 'The devices did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
        </p>
      ) : devicesLoading ? <p role="status" className="mt-2 text-text-secondary">Loading devices…</p> : (
        <p className="mt-2 text-text-secondary">
          {!totalDevices ? 'No devices yet.'
            : !mappedDevices.length ? 'No device has a place on the map yet. ' + how
              : !missing ? 'Every device is on the map.'
                : `${counted(missing, 'device is', 'devices are')} not on it. ${how}`}
          {(isError || isPaused || changed) && <span role="status" className="text-warning"> Status may be stale. Trying again.</span>}
        </p>
      )}
      {mappedDevices.length > 0 && (
        <div className="mt-5 overflow-hidden rounded-lg border border-border" style={{ height: 'max(420px, calc(100dvh - 15rem))' }}>
          <FleetMap key={tenantId || 'all'} devices={mappedDevices} exceptions={changed ? undefined : live?.exceptions} tenantId={tenantId ?? ''} />
        </div>
      )}
    </>
  )
}
