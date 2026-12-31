import type { ReactNode } from 'react'
import { it, expect, vi, afterEach } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { metricsApi, api, type FleetWorkspace, type FleetDevice } from '@/lib/api'
import { alertsApi } from '@/lib/alertsApi'
import { hourlyBuckets, hourlySeries } from '../monitoring/hourlyBuckets'
import { FleetHome } from '../fleet/Workspace'
import { family } from '../fleet/fleetIndex'
import providers from '../../../../backend/tests/fixtures/providers.json'

vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { tenant_id: 'tenant' } }),
  isSuperAdmin: () => false,
  canWrite: () => true,
}))
vi.mock('@/lib/eventsApi', () => ({eventsApi: {getEvents: async () => []}}))
const navigate = vi.fn()
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Link: ({ children, to, className }: { children: ReactNode; to: string; className?: string }) => (
    <a href={to} className={className}>
      {children}
    </a>
  ),
}))
const data = Array.from(
  { length: 1000 },
  (_, i) =>
    ({
      id: 'id' + i,
      tenant_id: 'tenant',
      tenant_name: 'Test',
      hostname: 'router-' + i,
      ip_address: '',
      device_type: 'routeros',
      site_name: 'Site ' + (i % 10),
      status: i === 812 ? 'offline' : 'online',
      upstream_id: i && i < 800 ? 'id0' : null,
      relationship: 'Upstream',
      last_seen: null,
      model: null,
      uptime_seconds: null,
      last_cpu_load: null,
      last_memory_used_pct: null,
    }) as FleetDevice,
)
afterEach(() => vi.restoreAllMocks())

it.each(providers)('identifies $provider in the fleet', (row) => {
  expect(family({ ...data[0], ...row })).toBe(row.platform)
})

function setup() {
  vi.spyOn(metricsApi, 'fleetDay').mockResolvedValue({ start: '', step_minutes: 15, devices: [] })
  vi.spyOn(metricsApi, 'workspace').mockImplementation(async (_, o) => {
    const page = o.page ?? 0
    const items =
      o.term === 'router-999'
        ? [data[999]]
        : o.issues
          ? [data[812]]
          : page
            ? data.slice(15, 30)
            : [data[812], ...data.slice(0, 14)]
    const related = { items: [], page: 0, pages: 1, total: 0 }
    return {
      total: 1000,
      issues: 1,
      online: 998,
      maintenance: 1,
      groups: {},
      sites: [],
      missing: false,
      matches: items.length === 1 ? 1 : 1000,
      directory: { items, page, pages: 67, total: 1000 },
      current: items.find((item) => item.id === o.focus) ?? items[0],
      parent: null,
      related,
      branches: {
        items: [
          { root: data[0], related: { items: [data[799]], page: 159, pages: 160, total: 799 } },
        ],
        page: 0,
        pages: 34,
        total: 201,
      },
      candidates: 1000,
      items: data.slice(0, 25),
    } as FleetWorkspace
  })
  return vi.spyOn(metricsApi, 'interfaces').mockResolvedValue([])
}
it('limits rendering, searches all 1,000 devices and fetches only one chart per selection', async () => {
  const requests = setup()
  const u = userEvent.setup()
  const { container } = render(<FleetHome mode="devices" />)
  await screen.findByText('1000 of 1000 devices')
  expect(container.querySelectorAll('.ws-list button')).toHaveLength(15)
  expect(requests).toHaveBeenCalledTimes(1)
  expect(requests.mock.calls[0][1]).toBe('id812')
  await u.click(screen.getByLabelText('Next page'))
  await screen.findByRole('heading', { name: 'router-15' })
  expect(requests).toHaveBeenCalledTimes(2)
  expect(metricsApi.workspace).toHaveBeenCalledWith(
    'tenant',
    expect.objectContaining({ page: 1 }),
    expect.anything(),
  )
  await u.type(screen.getByLabelText('Find a device'), 'router-999')
  expect(await screen.findByText('1 of 1000 devices')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'router-999' })).toBeVisible()
  await u.clear(screen.getByLabelText('Find a device'))
  await u.click(screen.getByLabelText('Needs review'))
  expect(await screen.findByRole('heading', { name: 'router-812' })).toBeVisible()
})
it('opens the correct child page deep in a large branch, without discovery', async () => {
  const requests = setup()
  const { container } = render(<FleetHome mode="network" focus="id799" />)
  await screen.findByText('router-799')
  expect(container.querySelector('.focused')).toHaveTextContent('router-799')
  expect(container.querySelectorAll('.ws-node').length).toBeLessThanOrEqual(36)
  expect(requests).not.toHaveBeenCalled()
})
it('surfaces firing alerts independently of device status and limits chart choices', async () => {
  setup()

  vi.spyOn(api, 'get').mockResolvedValue({ data: { native: null, sites: [] } })
  vi.spyOn(alertsApi, 'getAlerts').mockResolvedValue({ items: [], total: 2, page: 1, per_page: 4 })
  render(<FleetHome mode="overview" />)
  expect(await screen.findByText('2 active alerts')).toBeVisible()
  expect(screen.getByText('998 of 1000 devices are online')).toBeVisible()
  expect(screen.getByText('1 in maintenance')).toBeVisible()
  expect(screen.queryByText('No active alerts')).toBeNull()
  expect(screen.getByLabelText('Chart device').querySelectorAll('option')).toHaveLength(25)
})

it('keeps the last hour aligned and leaves missing rates blank', () => {
  const end = Date.parse('2026-01-01T10:00:00Z')
  const sample = {
    bucket: '2026-01-01T09:45:00Z',
    interface: 'port',
    avg_rx_bps: 0,
    avg_tx_bps: 400,
    max_rx_bps: 0,
    max_tx_bps: 400,
  }
  const points = [0,5,10,20,35].map(m => ({...sample,bucket:new Date(end - (60-m)*60000).toISOString()}))
  const series = hourlySeries(points,end)
  expect(series.slice(0,4)).toEqual(points.slice(0,4))
  expect(series[4].avg_rx_bps).toBeNull()
  expect(series.at(-1)?.avg_tx_bps).toBeNull()
  const rows = hourlyBuckets([sample], end)
  expect(rows).toHaveLength(61)
  expect(rows[45].avg_rx_bps).toBe(0)
  expect(rows[44].avg_rx_bps).toBeNull()
  expect(rows[60].avg_tx_bps).toBeNull()
})

it('does not advertise a clear fleet on alert and client failures', async () => {
  setup()
  vi.spyOn(api, 'get').mockResolvedValue({ data: { native: 1, sites: [{ unavailable: true }] } })
  vi.spyOn(alertsApi, 'getAlerts').mockRejectedValue(new Error('Unavailable'))
  render(<FleetHome mode="overview" />)
  expect(await screen.findByText(/Alert status unavailable/)).toBeVisible()
  expect(await screen.findByText('Wireless count unavailable')).toBeVisible()
  expect(screen.queryByText('No active alerts')).toBeNull()
})

it('requires a successful alert query before showing an empty state', async () => {
  const { AlertsPage } = await import('../alerts/AlertsPage')
  const get = vi.spyOn(alertsApi, 'getAlerts').mockRejectedValueOnce(new Error('Unavailable'))
  render(<AlertsPage />)
  await screen.findByText(/Couldn’t load active alerts/)
  expect(screen.queryByText('No active alerts')).toBeNull()
  get.mockResolvedValue({ items: [], total: 0, page: 1, per_page: 50 })
  await userEvent.click(screen.getByText('Retry'))
  expect(await screen.findByText('No active alerts')).toBeVisible()
})

it('does not claim healthy APs when the dashboard issue request fails', async () => {
  const { WirelessIssues } = await import('../dashboard/WirelessIssues')
  vi.spyOn(metricsApi, 'wirelessIssues').mockRejectedValue(new Error('Unavailable'))
  render(<WirelessIssues tenantId="tenant" />)
  expect(await screen.findByText(/Wireless issues unavailable/)).toBeVisible()
  expect(screen.queryByText(/healthy|no wireless issues/i)).toBeNull()
})

it('opens the keyboard selection and focuses fleet search', async () => {
  setup()
  const u = userEvent.setup()
  render(<FleetHome mode="devices" />)
  await screen.findByText('1000 of 1000 devices')
  await u.keyboard('j')
  await screen.findByRole('heading', { name: 'router-0' })
  await u.keyboard('{Enter}')
  expect(navigate).toHaveBeenCalledWith({
    to: '/tenants/$tenantId/devices/$deviceId',
    params: { tenantId: 'tenant', deviceId: 'id0' },
  })
  await u.keyboard('k')
  await screen.findByRole('heading', { name: 'router-812' })
  await u.keyboard('/')
  expect(screen.getByLabelText('Find a device')).toHaveFocus()
})

it('requests maintenance separately from actionable alerts', async () => {
  const { AlertsPage } = await import('../alerts/AlertsPage')
  const get = vi.spyOn(alertsApi, 'getAlerts').mockResolvedValue({ items: [], total: 0, page: 1, per_page: 50 })
  render(<AlertsPage filters={{ maintenance: true }} />)
  expect(await screen.findByText('No alerts under maintenance')).toBeVisible()
  expect(get).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ status: 'maintenance' }))
})
