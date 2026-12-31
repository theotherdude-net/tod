import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { FleetDevice } from '@/lib/api'
import { DeviceInfo } from './DeviceMarker'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, params, search, children }: {
    to: string
    params?: { tenantId: string; deviceId: string }
    search?: { view: string }
    children: React.ReactNode
  }) => {
    const path = params
      ? to.replace('$tenantId', params.tenantId).replace('$deviceId', params.deviceId)
      : to
    return <a href={search ? `${path}?view=${search.view}` : path}>{children}</a>
  },
}))

const device = {
  id: 'device-1', tenant_id: 'org-1', hostname: 'Router', device_type: 'routeros',
} as FleetDevice

it('opens the device Configure view from the map', () => {
  render(<DeviceInfo device={device} tenantId="org-1" status="online" maintenance={false} />)
  expect(screen.getByRole('link', { name: 'Configuration' }))
    .toHaveAttribute('href', '/tenants/org-1/devices/device-1?view=configure')
})

it('uses the device tenant in the all-organizations map', () => {
  render(<DeviceInfo device={device} tenantId="" status="online" maintenance={false} />)
  expect(screen.getByRole('link', { name: 'Configuration' }))
    .toHaveAttribute('href', '/tenants/org-1/devices/device-1?view=configure')
})

it('does not offer RouterOS configuration for a linked non-RouterOS device', () => {
  render(<DeviceInfo device={{ ...device, device_type: 'snmp', unifi_linked: true }}
    tenantId="org-1" status="online" maintenance={false} />)
  expect(screen.queryByRole('link', { name: 'Configuration' })).toBeNull()
})
