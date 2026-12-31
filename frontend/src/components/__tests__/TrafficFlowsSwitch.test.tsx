import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { Route } from '@/routes/_authenticated/traffic'
import { refreshEvery } from '@/components/monitoring/TimeRangeSelector'
import { metricsApi } from '@/lib/api'
import { telemetryApi } from '@/lib/telemetryApi'
import { flowsApi } from '@/lib/flows'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  createFileRoute: () => (options: object) => ({ options }),
}))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: { tenant_id: 'org' } }), isSuperAdmin: () => false }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))
afterEach(() => vi.restoreAllMocks())

const device = { id: 'd1', tenant_id: 'org', tenant_name: 'Org', hostname: 'edge-1', ip_address: '192.0.2.1', model: null }
const Page = (Route as unknown as { options: { component: React.ComponentType } }).options.component

it('offers Flows only when the collector is on, and hides the interface charts while Flows is shown', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([device] as never)
  const samples = vi.spyOn(metricsApi, 'interfaces').mockResolvedValue([])
  const sources = vi.spyOn(telemetryApi, 'sources').mockResolvedValue({ collector_enabled: false } as never)
  const top = vi.spyOn(flowsApi, 'top').mockResolvedValue({ items: [], coverage: null })
  const off = render(<Page />)
  await screen.findByText('edge-1')
  await vi.waitFor(() => expect(sources).toHaveBeenCalledWith('org'))
  expect(screen.queryByRole('button', { name: 'flows' })).toBeNull()
  expect(top).not.toHaveBeenCalled()
  off.unmount()

  sources.mockResolvedValue({ collector_enabled: true } as never)
  render(<Page />)
  await userEvent.click(await screen.findByRole('button', { name: 'flows' }))
  expect(await screen.findByText(/No device has sent flows in this window/)).toBeInTheDocument()
  expect(screen.queryByLabelText('Sort devices')).toBeNull()
  expect(screen.queryByText('edge-1')).toBeNull()
  expect(top).toHaveBeenCalledWith('org', expect.objectContaining({ limit: 100 }), expect.anything())
  const before = samples.mock.calls.length
  await userEvent.click(screen.getByRole('button', { name: 'interfaces' }))
  await screen.findByText('edge-1')
  expect(samples.mock.calls.length).toBeGreaterThanOrEqual(before)
  expect(screen.getByLabelText('Sort devices')).toBeInTheDocument()
})

it('opens the flows of one interface for the range shown on its chart', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([device] as never)
  const at = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
  vi.spyOn(metricsApi, 'interfaces').mockResolvedValue(
    [5, 4, 3].map((m) => ({ interface: 'ether1', bucket: at(m), avg_rx_bps: 9e6, avg_tx_bps: 9e6 })) as never,
  )
  const sources = vi.spyOn(telemetryApi, 'sources').mockResolvedValue({ collector_enabled: false } as never)
  const top = vi.spyOn(flowsApi, 'top').mockResolvedValue({ items: [], coverage: null })
  const off = render(<Page />)
  await screen.findByText(/Latest interval/)
  await vi.waitFor(() => expect(sources).toHaveBeenCalled())
  expect(screen.queryByRole('button', { name: /Flows for/ })).toBeNull()
  off.unmount()

  sources.mockResolvedValue({ collector_enabled: true } as never)
  render(<Page />)
  await userEvent.selectOptions(await screen.findByLabelText('Time range'), '6h')
  // Every device card can have an ether1, so the name says which device.
  await userEvent.click(await screen.findByRole('button', { name: 'Flows for ether1 on edge-1' }))
  expect(await screen.findByText('ether1 on edge-1')).toBeInTheDocument()
  expect((screen.getByLabelText('Flow time range') as HTMLSelectElement).value).toBe('6')
  expect(top).toHaveBeenLastCalledWith(
    'org',
    expect.objectContaining({ device_id: 'd1', interface_name: 'ether1' }),
    expect.anything(),
  )
  await userEvent.click(screen.getByRole('button', { name: 'Show all interfaces' }))
  await vi.waitFor(() => expect(screen.queryByText('ether1 on edge-1')).toBeNull())
  expect(screen.getByRole('button', { name: 'flows' })).toHaveAttribute('aria-pressed', 'true')
  // Removing the interface filter keeps the range the operator was reading.
  expect((screen.getByLabelText('Flow time range') as HTMLSelectElement).value).toBe('6')
  expect(top).toHaveBeenLastCalledWith('org', expect.objectContaining({ limit: 100 }), expect.anything())
})

it('gives the reason one device could not be read and offers another try', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([device] as never)
  vi.spyOn(telemetryApi, 'sources').mockResolvedValue({ collector_enabled: false } as never)
  const read = vi.spyOn(metricsApi, 'interfaces').mockRejectedValue(new Error('The database is busy'))
  render(<Page />)
  expect(await screen.findByRole('alert', {}, { timeout: 4000 })).toHaveTextContent('The database is busy')
  const before = read.mock.calls.length
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await vi.waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(before))
})

it('reads a long range less often than a short one', () => {
  expect(refreshEvery('1h')).toBe(30000)
  expect(refreshEvery('7d')).toBeGreaterThanOrEqual(10 * 60000)
})
