import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor } from '@/test/test-utils'
import { api } from '@/lib/api'
import { BulkCommands } from '../operations/BulkCommands'
import { RunReport } from '../operations/BulkRun'

const fleet = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  api: { get: vi.fn(), post: vi.fn() },
  devicesApi: { list: fleet.list },
  deviceGroupsApi: { list: async () => [{ id: 'g', name: 'Towers', device_count: 2 }] },
}))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: { id: 'u' } }) }))

const device = (i: number) => ({
  id: 'd' + i, hostname: 'router-' + i, ip_address: '192.0.2.' + i, model: 'RB5009', device_type: 'routeros',
  status: i % 2 ? 'online' : 'offline', groups: i > 3 ? [{ id: 'g', name: 'Towers' }] : [],
})
const fill = (count: number) => {
  const all = Array.from({ length: count }, (_, i) => device(i + 1))
  fleet.list.mockImplementation(async (_org: string, { page }: { page: number }) => ({ items: all.slice(page * 100 - 100, page * 100), total: count }))
}
const command = () => screen.findByLabelText('Command')

beforeEach(() => {
  vi.clearAllMocks()
  fill(5)
  vi.mocked(api.get).mockResolvedValue({ data: [] })
})

describe('Bulk commands', () => {
  it('sends the command to exactly the routers a filter selected', async () => {
    vi.mocked(api.post).mockResolvedValue({ data: { id: 'run' } })
    vi.mocked(api.get).mockImplementation(async (url: string) => ({ data: url.endsWith('/run')
      ? { id: 'run', state: 'ready', plan: { command: '/system/resource/print' }, impact: [], steps: [
        { id: 'd4', name: 'router-4', state: 'offline' }, { id: 'd5', name: 'router-5', state: 'pending' }] }
      : [] }))
    const user = userEvent.setup()
    render(<BulkCommands tenantId="org" />)
    await user.type(await command(), '/system/resource/print')
    expect(screen.getByRole('button', { name: /^Review/ })).toBeDisabled()
    await user.selectOptions(await screen.findByLabelText('Group'), 'g')
    await user.click(screen.getByRole('checkbox', { name: 'Select all 2' }))
    await user.click(screen.getByRole('button', { name: 'Review on 2 devices' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/tenants/org/bulk',
      { command: '/system/resource/print', ids: ['d4', 'd5'] }))
    expect(await screen.findByRole('heading', { name: 'Ready to run' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Run on 1' })).toBeDisabled()
  })

  it('gives the reason a run was refused', async () => {
    vi.mocked(api.post).mockRejectedValue(new AxiosError('Request failed with status code 403', undefined, undefined, undefined,
      { status: 403, data: { detail: 'Command blocked here' } } as AxiosResponse))
    const user = userEvent.setup()
    render(<BulkCommands tenantId="org" />)
    await user.type(await command(), '/tool/fetch')
    await user.click(await screen.findByRole('checkbox', { name: /router-1/ }))
    await user.click(screen.getByRole('button', { name: 'Review on 1 device' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Command blocked here')
  })

  it('names the limit while devices are being chosen, and draws a few rows of many', async () => {
    fill(201)
    const user = userEvent.setup()
    render(<BulkCommands tenantId="org" />)
    await user.type(await command(), '/system/resource/print')
    await user.click(await screen.findByRole('checkbox', { name: 'Select all 201' }))
    expect(screen.getByText(/up to 200 devices/)).toBeVisible()
    expect(screen.getByRole('button', { name: /^Review/ })).toBeDisabled()
    expect(screen.getAllByRole('checkbox').length).toBeLessThan(60)
  })

  it('offers another try when the device list does not load', async () => {
    fleet.list.mockRejectedValueOnce(new Error('offline'))
    const user = userEvent.setup()
    render(<BulkCommands tenantId="org" />)
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('checkbox', { name: /router-1/ })).toBeInTheDocument()
  })

  it('shows what the router said when it refused the command', async () => {
    vi.mocked(api.get).mockImplementation(async (url: string) => ({ data: url.includes('/output/')
      ? { error: 'no such command' }
      : { id: 'run', state: 'finished', plan: { command: '/nope' }, impact: [], steps: [{ id: 'd1', name: 'router-1', state: 'unknown' }] } }))
    const user = userEvent.setup()
    render(<RunReport tenant="org" id="run" />)
    await user.click(await screen.findByRole('button', { name: 'See why' }))
    expect(await screen.findByText('no such command')).toBeVisible()
  })
})
