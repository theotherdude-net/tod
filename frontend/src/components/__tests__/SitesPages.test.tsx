import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { SiteList } from '../sites/SiteList'
import { SiteDetail } from '../sites/SiteDetail'

const at = vi.hoisted(() => ({ role: 'tenant_admin', confirm: vi.fn(), navigate: vi.fn() }))
const calls = vi.hoisted(() => ({
  list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), devices: vi.fn(), inventory: vi.fn(),
  sectors: vi.fn(), sectorCreate: vi.fn(), sectorDelete: vi.fn(), assign: vi.fn(),
}))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  sitesApi: calls,
  devicesApi: { list: calls.devices },
  metricsApi: { fleetSummary: calls.inventory },
  sectorsApi: { list: calls.sectors, create: calls.sectorCreate, delete: calls.sectorDelete, assignDevice: calls.assign },
  wirelessApi: { getSiteLinks: async () => ({ items: [], total: 0 }) },
}))
vi.mock('@/lib/auth', async () => ({
  ...(await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')),
  useAuth: () => ({ user: { id: 'u', role: at.role, tenant_id: 'org' } }),
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))
vi.mock('@tanstack/react-router', async () => ({
  ...(await vi.importActual<typeof import('@tanstack/react-router')>('@tanstack/react-router')),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>, useNavigate: () => at.navigate,
}))

const refusal = (detail: string, status = 409) => new AxiosError('Request failed with status code ' + status, undefined, undefined, undefined,
  { status, data: { detail } } as AxiosResponse)
const site = (name: string, more = {}) => ({
  id: name, name, latitude: null, longitude: null, address: null, elevation: null, notes: null, device_count: 4, online_count: 4,
  online_percent: 100, alert_count: 0, created_at: '', updated_at: '', ...more,
})
const device = (n: number, more = {}) => ({ id: 'd' + n, hostname: 'router-' + n, status: 'online', uptime_seconds: 90000, sector_id: null, ...more })

beforeEach(() => {
  vi.clearAllMocks()
  at.role = 'tenant_admin'
  calls.list.mockResolvedValue({ sites: [site('North'), site('South', { online_count: 1, online_percent: 25, alert_count: 2 })], unassigned_count: 3 })
  calls.get.mockResolvedValue(site('North'))
  calls.devices.mockResolvedValue({ items: [device(1)], total: 1 })
  calls.inventory.mockResolvedValue([{ id: 'd1', last_cpu_load: 91, last_memory_used_pct: 40 }])
  calls.sectors.mockResolvedValue({ items: [{ id: 's', site_id: 'North', name: 'East', azimuth: 90, description: null, device_count: 0 }], total: 1 })
})

describe('Sites', () => {
  it('says how each site is doing in words, and how many devices have none', async () => {
    render(<SiteList tenantId="org" />)
    const south = (await screen.findByText('South')).closest('li')!
    expect(south).toHaveTextContent('1 of 4 online')
    expect(south).toHaveTextContent('2 alerts')
    expect(screen.getByText(/3 devices have no site/)).toBeVisible()
  })

  it('does not pass off a failed read as having no sites', async () => {
    calls.list.mockRejectedValue(refusal('Sites are unavailable', 503))
    render(<SiteList tenantId="org" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Sites are unavailable')
    expect(screen.queryByText(/no sites/i)).toBeNull()
  })

  it('offers a viewer nothing to change', async () => {
    at.role = 'viewer'
    render(<SiteList tenantId="org" />)
    await screen.findByText('North')
    expect(screen.queryByRole('button', { name: 'New site' })).toBeNull()
  })

  it('starts each new site empty and keeps the reason it was refused in view', async () => {
    calls.create.mockResolvedValueOnce(site('West')).mockRejectedValueOnce(refusal('A site named West already exists'))
    const user = userEvent.setup()
    render(<SiteList tenantId="org" />)
    await user.click(await screen.findByRole('button', { name: 'New site' }))
    await user.type(screen.getByLabelText('Name'), 'West')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await user.click(screen.getByRole('button', { name: 'New site' }))
    expect(screen.getByLabelText('Name')).toHaveValue('')
    await user.type(screen.getByLabelText('Name'), 'West')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
  })
})

describe('One site', () => {
  it('tells a site that did not load from one that is not there', async () => {
    calls.get.mockRejectedValue(refusal('The database is busy', 503))
    render(<SiteDetail tenantId="org" siteId="North" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The database is busy')
  })

  it('shows every device of a large site', async () => {
    const all = Array.from({ length: 130 }, (_, n) => device(n + 1))
    calls.devices.mockImplementation(async (_org: string, { page = 1 }: { page?: number }) => ({ items: all.slice(page * 100 - 100, page * 100), total: 130 }))
    render(<SiteDetail tenantId="org" siteId="North" />)
    expect(await screen.findByText('router-130')).toBeInTheDocument()
    expect(screen.getByText('router-1').closest('li')).toHaveTextContent('CPU 91%')
  })

  it('lets only an administrator delete the site', async () => {
    at.confirm.mockResolvedValue(true)
    calls.delete.mockResolvedValue(undefined)
    const user = userEvent.setup()
    const view = render(<SiteDetail tenantId="org" siteId="North" />)
    await user.click(await screen.findByRole('button', { name: 'Edit site' }))
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(calls.delete).toHaveBeenCalledWith('org', 'North')
    await waitFor(() => expect(at.navigate).toHaveBeenCalled())
    view.unmount()
    at.role = 'operator'
    render(<SiteDetail tenantId="org" siteId="North" />)
    await user.click(await screen.findByRole('button', { name: 'Edit site' }))
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
  })

  it('moves a device to a sector, and says why when it cannot', async () => {
    calls.assign.mockRejectedValue(refusal('That sector was removed', 404))
    const user = userEvent.setup()
    render(<SiteDetail tenantId="org" siteId="North" />)
    await user.click(await screen.findByRole('button', { name: 'Sectors' }))
    await user.selectOptions(await screen.findByLabelText('Sector of router-1'), 's')
    expect(calls.assign).toHaveBeenCalledWith('org', 'd1', 's')
    expect(await screen.findByRole('alert')).toHaveTextContent('That sector was removed')
  })

  it('says why a sector was not saved', async () => {
    calls.sectorCreate.mockRejectedValue(refusal('Azimuth must be below 360', 422))
    const user = userEvent.setup()
    render(<SiteDetail tenantId="org" siteId="North" />)
    await user.click(await screen.findByRole('button', { name: 'Sectors' }))
    await user.click(await screen.findByRole('button', { name: 'New sector' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('Name'), 'West')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Azimuth must be below 360')
  })
})
