import { memo, useEffect, useMemo, useRef, type RefObject } from 'react'
import { Marker } from 'react-leaflet'
import L from 'leaflet'
import { Link } from '@tanstack/react-router'
import type { FleetDevice } from '@/lib/api'
import { DeviceLink } from '@/components/ui/device-link'
import { counted, formatUptime } from '@/lib/utils'

declare module 'leaflet' {
  interface MarkerOptions {
    todDeviceId?: string
  }
}

interface DeviceMarkerProps {
  device: FleetDevice
  tenantId: string
  status: string
  maintenance: boolean
  select: (ids: string[]) => void
  group: RefObject<L.MarkerClusterGroup | null>
}

const STATUS_COLORS: Record<string, string> = {
  maintenance: 'hsl(var(--info))',
  online: 'hsl(var(--success))',
  offline: 'hsl(var(--error))',
  unknown: 'hsl(var(--unknown))',
}

function getStatusColor(status: string): string {
  return STATUS_COLORS[status] ?? STATUS_COLORS.unknown
}

function createMarkerIcon(status: string): L.DivIcon {
  const color = getStatusColor(status)
  return L.divIcon({
    className: `tod-marker-${status}`,
    html: `<div style="
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: ${color};
      border: 2px solid hsl(var(--panel));
      box-shadow: 0 1px 4px rgba(0,0,0,0.4);
    "></div>`,
    iconSize: [14, 14],
    iconAnchor: [7, 7],
    popupAnchor: [0, -10],
  })
}

const icons = {
  maintenance: createMarkerIcon('maintenance'),
  online: createMarkerIcon('online'),
  offline: createMarkerIcon('offline'),
  unknown: createMarkerIcon('unknown'),
}

const statusLabels: Record<string, string> = {
  online: 'Online',
  offline: 'Offline',
  unknown: 'Unknown',
}

export const DeviceMarker = memo(function DeviceMarker({ device, select, status, maintenance, group }: DeviceMarkerProps) {
  const marker = useRef<L.Marker>(null)
  const position = useMemo<[number, number]>(
    () => [device.latitude!, device.longitude!], [device.latitude, device.longitude],
  )
  const state = maintenance ? 'maintenance' : status === 'online' || status === 'offline' ? status : 'unknown'
  const previous = useRef(state)
  useEffect(() => {
    if (previous.current !== state && marker.current) group.current?.refreshClusters(marker.current)
    previous.current = state
  }, [group, state])
  const icon = icons[state]
  const eventHandlers = useMemo(() => ({
    click: () => select([device.id]),
  }), [device.id, select])
  return (
    <Marker ref={marker} position={position} icon={icon} title={device.hostname}
      todDeviceId={device.id} eventHandlers={eventHandlers} />
  )
})

export function DeviceInfo({ device, tenantId, status, maintenance }: Omit<DeviceMarkerProps, 'group' | 'select'>) {
  // In super_admin "all" mode, tenantId may be empty — fall back to device's own tenant_id.
  const resolvedTenantId = tenantId || device.tenant_id
  const canConfigure = resolvedTenantId && status === 'online' && device.device_type === 'routeros'
  const statusColor = getStatusColor(maintenance ? 'maintenance' : status)
  const statusLabel = statusLabels[status] ?? status

  return (
    <div className="text-sm break-words">
      <DeviceLink tenantId={resolvedTenantId} deviceId={device.id} className="text-base font-semibold">
        {device.hostname}
      </DeviceLink>
      <p className="mt-1 flex items-center gap-1.5">
        <span aria-hidden className="inline-block size-2 rounded-full" style={{ background: statusColor }} />
        {statusLabel}{maintenance && ' · Maintenance'}
      </p>
      <p className="mt-1 text-text-secondary">{[device.model, device.ip_address].filter(Boolean).join(', ')}</p>
      {!tenantId && device.tenant_name && <p className="text-text-secondary">{device.tenant_name}</p>}
      <div className="mt-2 space-y-0.5 text-text-secondary">
        {status === 'online' && device.uptime_seconds != null && <p>Up {formatUptime(device.uptime_seconds)}</p>}
        {status === 'online' && device.last_cpu_load != null && <p>CPU {device.last_cpu_load}%</p>}
        {status === 'online' && device.last_memory_used_pct != null && <p>Memory {device.last_memory_used_pct}%</p>}
        {!!device.client_count && (
          <p>{counted(device.client_count, 'client', 'clients')}{device.avg_signal != null && `, average ${device.avg_signal} dBm`}</p>
        )}
        {device.cpe_signal != null && <p>{device.cpe_signal} dBm{device.ap_hostname && ` to ${device.ap_hostname}`}</p>}
      </div>
      {canConfigure && (
        <Link
          to="/tenants/$tenantId/devices/$deviceId"
          params={{ tenantId: resolvedTenantId, deviceId: device.id }}
          search={{ view: 'configure' }}
          className="mt-3 block text-accent hover:underline"
        >
          Configuration
        </Link>
      )}
    </div>
  )
}
