import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { VpnPage } from './VpnPage'

const at = vi.hoisted(() => ({ role: 'tenant_admin', confirm: vi.fn(), inventory: vi.fn() }))
const vpn = vi.hoisted(() => ({
  getConfig: vi.fn(), setup: vi.fn(), updateConfig: vi.fn(), deleteConfig: vi.fn(), listPeers: vi.fn(), addPeer: vi.fn(), removePeer: vi.fn(), getPeerConfig: vi.fn(),
}))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: at.role, tenant_id: 'org' } }), isSuperAdmin: () => false,
  isTenantAdmin: () => at.role === 'tenant_admin', canWrite: () => at.role !== 'viewer',
}))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')), vpnApi: vpn, metricsApi: { inventory: at.inventory },
}))
vi.mock('./Downstream', () => ({ Downstream: () => null }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: string }) => <a href="/d">{children}</a> }))

const config = { id: 'v', tenant_id: 'org', subnet: '10.10.1.0/24', server_address: '10.10.1.1/24', endpoint: 'vpn.example.net:51820', is_enabled: true, peer_count: 3 }
const ago = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
const peer = (id: string, last: string | null) => ({ id, device_id: 'd-' + id, device_hostname: id, device_ip: '192.0.2.1', assigned_ip: '10.10.1.2/24', is_enabled: true, last_handshake: last, created_at: ago(9999) })

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  at.role = 'tenant_admin'
  at.confirm.mockResolvedValue(true)
  vpn.getConfig.mockResolvedValue(config)
  vpn.listPeers.mockResolvedValue([peer('north', ago(1)), peer('south', ago(500)), peer('west', null)])
  vpn.getPeerConfig.mockResolvedValue({ assigned_ip: '10.10.1.2/24', server_endpoint: config.endpoint, routeros_commands: ['/interface one', '/interface two'] })
})
afterEach(() => vi.unstubAllGlobals())
const row = async (name: string) => (await screen.findByText(name)).closest('li')!

it('never takes a failed read for a VPN that is not set up', async () => {
  vpn.getConfig.mockRejectedValue(new Error('The database is restarting'))
  render(<VpnPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.queryByRole('button', { name: 'Enable VPN' })).toBeNull()
})

it('never takes a failed read of the routers for having none', async () => {
  vpn.listPeers.mockRejectedValue(new Error('Peers are unavailable'))
  render(<VpnPage />)
  expect(await screen.findByText(/Peers are unavailable/)).toBeVisible()
  expect(screen.queryByText(/No routers/)).toBeNull()
})

it('tells a lost tunnel from one that never came up', async () => {
  render(<VpnPage />)
  expect(await row('north')).toHaveTextContent('Connected')
  expect(await row('south')).toHaveTextContent('Last seen')
  expect(await row('west')).toHaveTextContent('Never connected')
  expect(screen.getByText(/1 of 3 routers connected/)).toBeVisible()
})

it('changes the server address and gives the reason when it is refused', async () => {
  vpn.updateConfig.mockRejectedValueOnce(new Error('Enter a name or IPv4 address')).mockResolvedValue(config)
  const user = userEvent.setup()
  render(<VpnPage />)
  await user.click(await screen.findByRole('button', { name: 'Change server address' }))
  const field = screen.getByLabelText('Server address')
  expect(field).toHaveValue('vpn.example.net:51820')
  await user.clear(field)
  await user.type(field, '192.0.2.9')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Enter a name or IPv4 address')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(vpn.updateConfig).toHaveBeenLastCalledWith('org', { endpoint: '192.0.2.9' })
})

it('offers every RouterOS router not yet on the VPN, then shows the commands for the one added', async () => {
  at.inventory.mockResolvedValue([
    { id: 'd-north', hostname: 'north', ip_address: '192.0.2.1', device_type: 'routeros' },
    { id: 'sw', hostname: 'a-switch', ip_address: '192.0.2.8', device_type: 'snmp' },
    ...Array.from({ length: 120 }, (_, i) => ({ id: 'n' + i, hostname: 'site-' + i, ip_address: '192.0.2.9', device_type: 'routeros' })),
  ])
  vpn.addPeer.mockResolvedValue(peer('site-119', null))
  const user = userEvent.setup()
  render(<VpnPage />)
  await user.click(await screen.findByRole('button', { name: 'Add router' }))
  const form = within(screen.getByRole('dialog'))
  await form.findByText('site-0')
  expect(form.queryByText('a-switch')).toBeNull()
  expect(form.queryByText('north')).toBeNull()
  expect(form.getAllByRole('button', { name: /^Add site-/ })).toHaveLength(50)
  await user.type(form.getByRole('searchbox'), 'site-119')
  await user.click(form.getByRole('button', { name: 'Add site-119' }))
  expect(vpn.addPeer).toHaveBeenCalledWith('org', 'n119')
  expect(await screen.findByText(/\/interface one/)).toBeVisible()
})

it('says why commands did not load, and warns when they lack an address', async () => {
  vpn.getPeerConfig.mockRejectedValueOnce(new Error('Peer not found'))
  const user = userEvent.setup()
  render(<VpnPage />)
  await user.click(await screen.findByRole('button', { name: 'Setup commands for north' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Peer not found')
  vpn.getPeerConfig.mockResolvedValue({ assigned_ip: '10.10.1.2/24', server_endpoint: 'YOUR_SERVER_IP:51820', routeros_commands: ['/interface one'] })
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText(/no server address yet/)).toBeVisible()
})

it('lets a viewer see the tunnels and change nothing', async () => {
  at.role = 'viewer'
  render(<VpnPage />)
  await screen.findByText('north')
  expect(screen.queryByRole('button', { name: /Add|Remove|Change|Setup|Delete|Turn/ })).toBeNull()
})
