import { createClusterIcon } from './cluster'
import { type KeyboardEvent, type MouseEvent, useEffect, useRef, useState } from 'react'
import { MapContainer, TileLayer, useMap } from 'react-leaflet'
import MarkerClusterGroup from 'react-leaflet-cluster'
import L from 'leaflet'
import type { FleetDevice, MapStatus } from '@/lib/api'
import { DeviceStatus } from '@/components/ui/device-status'
import { X } from 'lucide-react'
import { DeviceInfo, DeviceMarker } from './DeviceMarker'

import 'leaflet/dist/leaflet.css'

interface FleetMapProps {
  devices: FleetDevice[]
  tenantId: string
  exceptions?: MapStatus['exceptions']
}

const DEFAULT_CENTER: [number, number] = [39.8, -89.6]
const DEFAULT_ZOOM = 5

function focusMap(event: MouseEvent<HTMLDivElement>) {
  // Leaflet focuses its container on mousedown. Scrolling the page then moves
  // the pin away from the pointer before the click arrives.
  const { target } = event
  if (target instanceof Element && target.closest('.leaflet-marker-icon')) {
    target.closest<HTMLElement>('.leaflet-container')?.focus({ preventScroll: true })
  }
}

function activateMarker(event: KeyboardEvent<HTMLDivElement>) {
  if (event.key !== 'Enter' && event.key !== ' ') return
  const { target } = event
  if (target instanceof HTMLElement && target.matches('.leaflet-marker-icon')) {
    event.preventDefault()
    target.click()
  }
}

function AutoFitBounds({ devices }: { devices: FleetDevice[] }) {
  const map = useMap()
  const fitted = useRef(false)

  useEffect(() => {
    const observer = new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true }))
    observer.observe(map.getContainer())
    return () => observer.disconnect()
  }, [map])

  useEffect(() => {
    if (fitted.current) return
    fitted.current = true
    if (devices.length === 0) {
      map.setView(DEFAULT_CENTER, DEFAULT_ZOOM)
      return
    }

    const bounds = L.latLngBounds(
      devices.map((d) => [d.latitude!, d.longitude!] as [number, number]),
    )

    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15 })
  }, [devices, map])

  return null
}

export function FleetMap({ devices, tenantId, exceptions }: FleetMapProps) {
  const group = useRef<L.MarkerClusterGroup>(null)
  const [selection, select] = useState<string[]>([])
  const selected = selection.length ? devices.filter(d => selection.includes(d.id)) : []
  function inspectCluster(event: L.LeafletMouseEvent) {
    const cluster = event.layer as L.MarkerCluster
    if (cluster.getChildCount() <= 12) {
      select(cluster.getAllChildMarkers().map(marker => marker.options.todDeviceId!))
    }
  }
  function details(device: FleetDevice) {
    const change = exceptions?.[device.id]
    return {
      device, tenantId,
      status: exceptions ? change?.status ?? 'online' : device.status,
      maintenance: exceptions ? !!change?.maintenance : !!device.in_maintenance,
    }
  }
  return (
    <div
      className="relative isolate h-full"
      onMouseDownCapture={focusMap}
      onKeyDownCapture={activateMarker}
    >
      <MapContainer
        center={DEFAULT_CENTER}
        zoom={DEFAULT_ZOOM}
        className="h-full w-full"
        scrollWheelZoom
        maxZoom={19}
        style={{ background: 'hsl(var(--background))' }}
      >
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
          url="/osm-tiles/{z}/{x}/{y}.png"
          maxZoom={19}
        />
        <AutoFitBounds devices={devices} />
        <MarkerClusterGroup
          ref={group}
          onClick={inspectCluster}
          chunkedLoading
          iconCreateFunction={createClusterIcon}
          maxClusterRadius={50}
          spiderfyOnMaxZoom
          showCoverageOnHover={false}
        >
          {devices.map((device) => (
            <DeviceMarker key={device.id} {...details(device)} select={select} group={group} />
          ))}
        </MarkerClusterGroup>
      </MapContainer>
      {selected.length > 0 && (
        <aside aria-label="Map selection"
          className="absolute right-2 top-2 z-[1001] w-72 max-w-[calc(100%-4rem)] max-h-[calc(100%-3rem)] overflow-auto rounded-lg border border-border bg-panel p-4 text-text-primary shadow-lg"
          onKeyDown={e => { if (e.key === 'Escape') select([]) }}>
          <button type="button" className="float-right ml-2 rounded-full p-1 hover:bg-elevated"
            aria-label="Close map details" onClick={() => select([])}><X size={16} /></button>
          {selected.length === 1 ? <DeviceInfo {...details(selected[0])} /> : (
            <>
              <h2 className="mb-2 font-semibold">{selected.length} devices</h2>
              {selected.map(device => {
                const { status, maintenance } = details(device)
                return (
                  <button key={device.id} type="button" onClick={() => select([device.id])}
                    className="block w-full border-t border-border py-2 text-left text-sm break-words hover:bg-elevated">
                    {device.hostname} · {device.ip_address}
                    <span className="block text-text-secondary">
                      {!tenantId && device.tenant_name && device.tenant_name + ' '}
                      <DeviceStatus status={status} maintenance={maintenance} />
                    </span>
                  </button>
                )
              })}
            </>
          )}
        </aside>
      )}
    </div>
  )
}
