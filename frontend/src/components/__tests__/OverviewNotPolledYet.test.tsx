import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@/test/test-utils'
import type { FleetDevice, FleetWorkspace } from '@/lib/api'
import { Overview } from '@/components/fleet/Overview'
import { notPolledYet } from '@/components/fleet/firstPoll'

const who = vi.hoisted(() => ({ write: true }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'u', tenant_id: 'org-1' } }),
  canWrite: () => who.write,
  isSuperAdmin: () => false,
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return { ...actual, api: { ...actual.api, get: vi.fn().mockReturnValue(new Promise(() => {})) } }
})
vi.mock('@/lib/alertsApi', () => ({
  alertsApi: { getAlerts: vi.fn().mockReturnValue(new Promise(() => {})) },
}))
vi.mock('@/components/dashboard/EventsTimeline', () => ({ EventsTimeline: () => null }))
vi.mock('@/components/fleet/WorkspaceParts', () => ({
  Freshness: () => null, Glyph: () => null, Node: () => null, Related: () => null,
  Status: () => null, Traffic: () => null,
}))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to, params, search }: {
    children: React.ReactNode; to: string; params?: Record<string, string>; search?: Record<string, string>
  }) => (
    <a href={to.replace('$tenantId', params?.tenantId ?? '') + (search ? '?' + new URLSearchParams(search) : '')}>
      {children}
    </a>
  ),
}))

const device = (over: Partial<FleetDevice>): FleetDevice => ({
  id: 'device-1', hostname: 'edge-1', ip_address: '192.0.2.1', status: 'unknown', model: null,
  device_type: 'routeros', last_seen: null, uptime_seconds: null, last_cpu_load: null,
  last_memory_used_pct: null, latitude: null, longitude: null, tenant_id: 'org-1',
  tenant_name: 'Example Networks', client_count: null, avg_signal: null, cpe_signal: null,
  ap_hostname: null, ...over,
})
function show(current: FleetDevice) {
  const page = { items: [], page: 0, pages: 1, total: 0 }
  const index = {
    total: 3, issues: 1, online: 2, groups: {}, sites: [], missing: false, matches: 3, candidates: 3,
    items: [current], directory: page, current, parent: null, related: page, branches: page,
  } as unknown as FleetWorkspace
  const active = { isSuccess: true, isError: false, data: { items: [], total: 0 } }
  return render(
    <Overview index={index} tenant="org-1" updated={0} options={{ mode: 'overview' }} change={vi.fn()} active={active as never} />,
  )
}
const LINK = 'What was tested when it was added'

afterEach(() => {
  cleanup()
  who.write = true
})

describe('a device that has been added and not yet polled', () => {
  it.each([
    ['saved, nothing has looked at it', { status: 'unknown' }],
    ['online only from the handshake made when it was added', { status: 'online', stale: true }],
  ])('%s: heads Overview as not polled yet, with the way back to its result', (_, over) => {
    show(device(over))
    expect(screen.getByRole('heading', { level: 2, name: 'edge-1 · Not polled yet' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: LINK })).toHaveAttribute(
      'href', '/tenants/org-1/devices/add?device=device-1',
    )
    // It is in the count to review and not in the count reporting.
    expect(screen.getByRole('heading', { level: 1, name: '2 of 3 devices are online' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '1 device needs review' })).toBeInTheDocument()
  })

  it('offers the way back only to someone who may run the test', () => {
    who.write = false
    show(device({}))
    expect(screen.getByRole('heading', { level: 2, name: 'edge-1 · Not polled yet' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: LINK })).not.toBeInTheDocument()
  })
})

describe('devices that are not called "not polled yet"', () => {
  it.each([
    ['polled and offline', { status: 'offline', last_seen: '2026-12-24T20:15:00Z' }, 'edge-1 · offline'],
    // An SNMP device whose polls fail is reported offline and keeps no time of last contact.
    ['reported offline with no time', { status: 'offline', device_type: 'snmp' }, 'edge-1 · offline'],
    ['polled, then contact overdue', { status: 'online', stale: true, last_seen: '2026-12-24T20:15:00Z' }, 'edge-1 · Last contact overdue'],
    // Devices TOD learns about from a controller are not polled by address.
    ['a Proxmox guest', { status: 'unknown', device_type: 'proxmox' }, 'edge-1 · unknown'],
    ['a UniFi device', { status: 'unknown', device_type: 'snmp', unifi_linked: true }, 'edge-1 · unknown'],
  ])('%s keeps the words it had', (_, over, headline) => {
    const d = device(over as Partial<FleetDevice>)
    expect(notPolledYet(d)).toBe(false)
    show(d)
    expect(screen.getByRole('heading', { level: 2, name: headline })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: LINK })).not.toBeInTheDocument()
  })
})
