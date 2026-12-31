import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor } from '@/test/test-utils'
import { SNMPProfileEditorPage } from './SNMPProfileEditorPage'

const calls = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), parseMib: vi.fn(), testProfile: vi.fn() }))
vi.mock('@/lib/api', async () => ({ ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')), snmpProfilesApi: calls }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), canWrite: () => true }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: async () => true }))

const uptime = { oid: '1.3.6.1.2.1.1.3.0', name: 'uptime', type: 'timeticks' }
const contents = {
  version: 1, supplemental_ports: { 3: 'uplink' },
  poll_groups: { fast: { interval_multiplier: 1, scalars: [uptime], tables: [] }, slow: { interval_multiplier: 30, scalars: [], tables: [{ oid: '1.3.6.1.2.1.2.2' }] } },
}
// As the server answers: the list leaves out what a template collects.
const listed = (id: string, name: string, more = {}) => ({ id, name, description: 'Notes', category: 'switch', sys_object_id: null, vendor: null, is_system: false, device_count: 0, ...more })

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  calls.list.mockResolvedValue([listed('sys', 'Generic', { is_system: true }), listed('mine', 'Edge switch', { device_count: 4 })])
  calls.get.mockImplementation(async (_: string, id: string) => ({ ...listed(id, id === 'sys' ? 'Generic' : 'Edge switch'), device_count: 0, profile_data: contents }))
  calls.update.mockResolvedValue({})
  calls.create.mockResolvedValue({})
})

it('opens a template with what it collects, and saves nothing away', async () => {
  const user = userEvent.setup()
  render(<SNMPProfileEditorPage tenantId="org" />)
  await user.click(await screen.findByRole('button', { name: 'Edit Edge switch' }))
  expect(await screen.findByText('uptime')).toBeVisible()
  expect(screen.getByText(/4 devices use it. A change applies/)).toBeVisible()
  const name = screen.getByLabelText('Name of this SNMP collection template')
  await user.clear(name)
  await user.type(name, 'Edge switch two')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(calls.update).toHaveBeenCalled())
  const [, id, sent] = calls.update.mock.calls[0]
  expect(id).toBe('mine')
  expect(sent.name).toBe('Edge switch two')
  expect(sent.profile_data.poll_groups.fast.scalars).toEqual([uptime])
  expect(sent.profile_data.poll_groups.slow.tables).toEqual(contents.poll_groups.slow.tables)
  expect(sent.profile_data.supplemental_ports).toEqual({ 3: 'uplink' })
})

it('copies a built-in template with what it collects', async () => {
  const user = userEvent.setup()
  render(<SNMPProfileEditorPage tenantId="org" />)
  await user.click(await screen.findByRole('button', { name: 'Copy Generic' }))
  expect(await screen.findByText('uptime')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org', expect.objectContaining({ name: 'Generic (custom)' })))
  expect(calls.create.mock.calls[0][1].profile_data.poll_groups.fast.scalars).toEqual([uptime])
})

it('never opens an empty editor when the contents did not load', async () => {
  calls.get.mockRejectedValue(new Error('The database is restarting'))
  render(<SNMPProfileEditorPage tenantId="org" />)
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Edge switch' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
})

it('can empty a description, and refuses an OID twice or one that is not an OID', async () => {
  const user = userEvent.setup()
  render(<SNMPProfileEditorPage tenantId="org" />)
  await user.click(await screen.findByRole('button', { name: 'Edit Edge switch' }))
  await user.clear(await screen.findByLabelText('Description'))
  await user.type(screen.getByLabelText('OID'), uptime.oid)
  await user.type(screen.getByLabelText('Name'), 'again')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  expect(screen.getByRole('alert')).toHaveTextContent('already')
  await user.clear(screen.getByLabelText('OID'))
  await user.type(screen.getByLabelText('OID'), 'uptime')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  expect(screen.getByRole('alert')).toHaveTextContent('numbers and dots')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(calls.update).toHaveBeenCalledWith('org', 'mine', expect.objectContaining({ description: null })))
})

it('says a template in use cannot be deleted, and gives the reason a list did not load', async () => {
  const first = render(<SNMPProfileEditorPage tenantId="org" />)
  expect(await screen.findByRole('button', { name: 'Delete Edge switch' })).toBeDisabled()
  expect(screen.getByText(/4 devices use it/)).toBeVisible()
  first.unmount()
  calls.list.mockRejectedValue(new Error('No answer from TOD'))
  render(<SNMPProfileEditorPage tenantId="org" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('No answer from TOD')
  expect(screen.queryByText(/None yet/)).toBeNull()
})
