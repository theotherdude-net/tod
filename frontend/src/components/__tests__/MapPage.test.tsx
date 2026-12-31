import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { MapPage } from '../map/MapPage'

const calls = vi.hoisted(() => ({ summary: vi.fn(), status: vi.fn() }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  metricsApi: { fleetSummary: calls.summary, mapStatus: calls.status },
}))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: { tenant_id: 'org' } }), isSuperAdmin: () => false }))
vi.mock('../map/FleetMap', () => ({ FleetMap: ({ devices }: { devices: unknown[] }) => <p>map of {devices.length}</p> }))

const device = (id: string, latitude: number | null) => ({ id, hostname: id, latitude, longitude: latitude })
beforeEach(() => {
  vi.clearAllMocks()
  calls.status.mockResolvedValue({ mapped: 1, exceptions: {} })
})

it('says how many devices have no place, and how to give them one', async () => {
  calls.summary.mockResolvedValue([device('a', 1), device('b', null), device('c', null)])
  render(<MapPage />)
  expect(await screen.findByText('map of 1')).toBeInTheDocument()
  expect(screen.getByText(/2 devices are not on it/)).toHaveTextContent(/latitude and longitude/)
})

it('tells a failed read from an empty fleet, and tries again', async () => {
  calls.summary.mockRejectedValueOnce(new Error('The fleet timed out')).mockResolvedValue([])
  render(<MapPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The fleet timed out')
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText(/No devices yet/)).toBeInTheDocument()
})
