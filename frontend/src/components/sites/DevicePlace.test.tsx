import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { DevicePlace } from './DevicePlace'

const role = vi.hoisted(() => ({ write: true }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), canWrite: () => role.write }))

const device = (more = {}) => ({ id: 'd1', site_id: 'tower', site_name: 'Tower', sector_id: null, sector_name: null, ...more }) as never
const row = (label: string, value: React.ReactNode) => <div aria-label={label}>{value}</div>
let put: ReturnType<typeof vi.spyOn>
let get: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  role.write = true
  get = vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: String(url).endsWith('/sites/tower/sectors')
      ? { items: [{ id: 's0', name: 'North', azimuth: 0 }, { id: 's1', name: 'South', azimuth: 180 }], total: 2 }
      : String(url).endsWith('/sectors') ? { items: [], total: 0 }
      : { sites: [{ id: 'tower', name: 'Tower' }, { id: 'office', name: 'Office' }], unassigned_count: 0 },
  }))
  put = vi.spyOn(api, 'put').mockResolvedValue({ data: null })
})
afterEach(() => vi.restoreAllMocks())

it('puts a device in a sector of its site, and takes it out', async () => {
  const { rerender } = render(<DevicePlace tenantId="org" device={device()} row={row} />)
  const sector = await screen.findByRole('combobox', { name: 'Sector' })
  expect([...(sector as HTMLSelectElement).options].map(o => o.textContent)).toEqual(['No sector', 'North, 0°', 'South, 180°'])
  await userEvent.selectOptions(sector, 's1')
  expect(put).toHaveBeenLastCalledWith('/api/tenants/org/devices/d1/sector', { sector_id: 's1' })
  rerender(<DevicePlace tenantId="org" device={device({ sector_id: 's1', sector_name: 'South' })} row={row} />)
  expect(screen.getByRole('combobox', { name: 'Sector' })).toHaveValue('s1')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Sector' }), '')
  expect(put).toHaveBeenLastCalledWith('/api/tenants/org/devices/d1/sector', { sector_id: null })
})

it('has no sector choice without a site or on a site without sectors', async () => {
  const { unmount } = render(<DevicePlace tenantId="org" device={device({ site_id: null, site_name: null })} row={row} />)
  expect(await screen.findByRole('option', { name: 'Office' })).toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: 'Sector' })).toBeNull()
  expect(get.mock.calls.some((call: unknown[]) => String(call[0]).endsWith('/sectors'))).toBe(false)
  unmount()
  render(<DevicePlace tenantId="org" device={device({ site_id: 'office' })} row={row} />)
  await vi.waitFor(() => expect(get).toHaveBeenCalledWith('/api/tenants/org/sites/office/sectors'))
  expect(await screen.findByRole('combobox', { name: 'Site' })).toHaveValue('office')
  expect(screen.queryByRole('combobox', { name: 'Sector' })).toBeNull()
})

it('moves a device to another site and out of any', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: null })
  const remove = vi.spyOn(api, 'delete').mockResolvedValue({ data: null })
  render(<DevicePlace tenantId="org" device={device()} row={row} />)
  await screen.findByRole('option', { name: 'Office' })
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Site' }), 'office')
  expect(post).toHaveBeenCalledWith('/api/tenants/org/sites/office/devices/d1')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Site' }), '')
  expect(remove).toHaveBeenCalledWith('/api/tenants/org/sites/tower/devices/d1')
})

it('only names the place for a viewer', () => {
  role.write = false
  render(<DevicePlace tenantId="org" device={device({ sector_id: 's0', sector_name: 'North' })} row={row} />)
  expect(screen.queryByRole('combobox')).toBeNull()
  expect(screen.getByLabelText('Site')).toHaveTextContent('Tower')
  expect(screen.getByLabelText('Sector')).toHaveTextContent('North')
})
