// The Configuration page: choosing a device, moving around its menus, and saying what the router said.
import { afterEach, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { metricsApi, type InventoryDevice } from '@/lib/api'
import { configEditorApi } from '@/lib/configEditorApi'
import { useAuth } from '@/lib/auth'
import { checkWarning } from '@/test/warningDialog'
import { ConfigEditorPage } from '@/components/config-editor/ConfigEditorPage'

vi.mock('@tanstack/react-router', () => ({ useLocation: () => undefined }))
afterEach(() => vi.restoreAllMocks())

const device = (i: number, over = {}) => ({
  id: 'd' + i, hostname: 'router-' + i, ip_address: '192.0.2.' + i, status: 'online', device_type: 'routeros', model: 'RB5009', ...over,
}) as InventoryDevice
const refused = (detail: string) =>
  new AxiosError('Request failed with status code 502', undefined, undefined, undefined, { status: 502, data: { detail } } as AxiosResponse)

function open(devices: InventoryDevice[], role = 'operator') {
  useAuth.setState({ user: { id: 'u1', role, tenant_id: 'org' } as never, isAuthenticated: true, isLoading: false })
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue(devices)
  const browse = vi.spyOn(configEditorApi, 'browse').mockResolvedValue({ success: true, entries: [{ '.id': '*1', name: 'ether1' }], error: null, path: '' })
  render(<ConfigEditorPage />)
  return browse
}
const choose = async (name: RegExp) => userEvent.click(await screen.findByRole('button', { name }))

it('lists the devices to choose from, finds one by name or address, and says what is left out', async () => {
  open([...Array.from({ length: 80 }, (_, i) => device(i + 1)), device(90, { status: 'offline' }), device(91, { device_type: 'snmp' })])
  expect(await screen.findByRole('button', { name: /router-1 / })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /router-9[01]/ })).toBeNull()
  expect(screen.getByText(/^Showing 50 of 80/)).toBeInTheDocument()
  await userEvent.type(screen.getByRole('searchbox', { name: 'Find a device' }), '192.0.2.77')
  expect(within(screen.getByRole('list')).getAllByRole('button')).toHaveLength(1)
  await choose(/router-77/)
  expect(await screen.findByText('1 entry')).toBeInTheDocument()
})

it('opens a menu from the list and an address typed by hand', async () => {
  const browse = open([device(1)])
  await choose(/router-1/)
  await screen.findByText('1 entry')
  await userEvent.click(screen.getByRole('button', { name: 'ip' }))
  await userEvent.click(screen.getByRole('button', { name: 'address' }))
  await waitFor(() => expect(browse).toHaveBeenLastCalledWith('org', 'd1', '/ip/address'))
  expect(screen.getByRole('button', { name: 'address' })).toHaveAttribute('aria-current', 'page')
  // A list that has menus below it can be opened again.
  await userEvent.click(screen.getAllByRole('button', { name: 'interface' })[1])
  await waitFor(() => expect(browse).toHaveBeenLastCalledWith('org', 'd1', '/interface'))
  await userEvent.type(screen.getByRole('textbox', { name: 'Go to a menu' }), 'caps-man/interface{Enter}')
  await waitFor(() => expect(browse).toHaveBeenLastCalledWith('org', 'd1', '/caps-man/interface'))
})

it('says in the router\'s words why a menu could not be read, and can try again', async () => {
  const browse = open([device(1)])
  browse.mockRejectedValue(refused('Device command timed out'))
  await choose(/router-1/)
  expect(await screen.findByRole('alert')).toHaveTextContent('Device command timed out')
  expect(screen.queryByText(/menu category/)).toBeNull()
  const before = browse.mock.calls.length
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(browse.mock.calls.length).toBeGreaterThan(before))
})

it('points to the menus below when a menu cannot be listed itself', async () => {
  open([device(1)]).mockRejectedValue(refused('no such command prefix'))
  await choose(/router-1/)
  expect(await screen.findByText(/no list of its own/)).toBeInTheDocument()
})

it('adds the first entry to an empty list, and shows the router\'s reason when it refuses', async () => {
  open([device(1)]).mockResolvedValue({ success: true, entries: [], error: null, path: '' })
  const add = vi.spyOn(configEditorApi, 'addEntry').mockRejectedValueOnce(refused('failure: already have such address')).mockResolvedValue({} as never)
  await choose(/router-1/)
  await userEvent.click(await screen.findByRole('button', { name: 'Add' }))
  const form = await screen.findByRole('dialog')
  await userEvent.type(within(form).getByRole('textbox', { name: 'Another property' }), 'address{Enter}')
  await userEvent.type(within(form).getByRole('textbox', { name: 'address' }), '192.0.2.9/24')
  await userEvent.click(within(form).getByRole('button', { name: 'Add' }))
  expect(await within(form).findByText('failure: already have such address')).toBeInTheDocument()
  expect(add).toHaveBeenCalledWith('org', 'd1', '/interface', { address: '192.0.2.9/24' })
  await userEvent.click(within(form).getByRole('button', { name: 'Add' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('announces the warning before sending a confirmed deletion immediately', async () => {
  const user = userEvent.setup()
  const remove = vi.spyOn(configEditorApi, 'removeEntry').mockResolvedValue({ success: true, data: [], error: null })
  open([device(1)])
  await choose(/router-1/)
  const opener = await screen.findByRole('button', { name: 'Delete ether1' })
  await checkWarning(opener, 'Delete this entry?',
    'Remove this entry from router-1 · /interface? This applies immediately without automatic rollback.')
  expect(remove).not.toHaveBeenCalled()
  await user.click(opener)
  const dialog = await screen.findByRole('dialog')
  await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  expect(remove).toHaveBeenCalledExactlyOnceWith('org', 'd1', '/interface', '*1')
})

it('lets a viewer look and change nothing', async () => {
  open([device(1)], 'viewer')
  await choose(/router-1/)
  await screen.findByText('1 entry')
  expect(screen.queryByRole('button', { name: /Add|Edit|Delete|Run a command/ })).toBeNull()
})
