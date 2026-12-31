import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { IntegrationCenter } from '@/components/fleet/IntegrationCenter'
import { api, metricsApi } from '@/lib/api'

const role = vi.hoisted(() => ({ admin: true, root: false }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { tenant_id: 'org' } }),
  isTenantAdmin: () => role.admin,
  isSuperAdmin: () => role.root,
}))
vi.mock('@/lib/store', () => ({ useUIStore: (pick: (s: object) => unknown) => pick({ selectedTenantId: 'org' }) }))
vi.mock('@/components/fleet/IntegrationPreview', () => ({ IntegrationPreview: () => null }))
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Object.assign(role, { admin: true, root: false })
})

it.each([false, true])('protects enrollment on insecure origins (secure=%s)', async (secure) => {
  vi.stubGlobal('isSecureContext', secure)
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([])
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/agents')
      ? []
      : [
          {
            id: 's',
            label: 'Site',
            count: 2,
            gaps: 1,
            last_sync: new Date().toISOString(),
            capabilities: ['health'],
          },
        ],
  }))
  const send = vi
    .spyOn(api, 'post')
    .mockResolvedValue({ data: { code: 'one-time-test', id: 'remote' } })
  const user = userEvent.setup()
  render(<IntegrationCenter />)
  expect(await screen.findByText('Partial')).toBeInTheDocument()
  await user.click(screen.getByText('Enroll remote poller'))
  if (!secure) {
    expect(screen.getByText(/localhost tunnel/)).toBeInTheDocument()
    expect(send).not.toHaveBeenCalled()
    return
  }
  await user.type(screen.getByLabelText('Site label'), 'West')
  await user.click(screen.getByRole('button', { name: 'Generate pairing code' }))
  expect(await screen.findByText('one-time-test')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'One-time pairing code' })).toBeInTheDocument()
  expect(screen.getByText('tod-agent agent.json --pair')).toBeInTheDocument()
  expect(screen.getByText('tod-agent agent.json')).toBeInTheDocument()
  const copy = vi.spyOn(navigator.clipboard, 'writeText')
  expect(copy).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Copy code' }))
  expect(copy).toHaveBeenCalledWith('one-time-test')
  copy.mockRejectedValueOnce(new Error('denied'))
  await user.click(screen.getByRole('button', { name: 'Copy code' }))
  expect(await screen.findByText(/copy it manually/i)).toBeInTheDocument()
  expect(send).toHaveBeenCalledWith('/api/tenants/org/agents', {
    label: 'West',
    interval: 60,
    checks: [],
    devices: [],
  })
  await user.click(screen.getByText('Done'))
  expect(screen.queryByText('one-time-test')).toBeNull()
})

it('opens read-only Proxmox resources and keeps guest allocation separate from storage usage', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([])
  const source = {
    id: 'pve',
    label: 'Lab VE',
    provider: 'proxmox',
    mode: 'Proxmox VE',
    count: 2,
    gaps: 0,
    monitor: true,
    last_sync: new Date().toISOString(),
    capabilities: ['inventory'],
  }
  const guest = {
    identity: { source_id: 'v1' },
    kind: 'qemu',
    name: 'Demo guest',
    resource_id: 'qemu/123',
    model: 'Virtual machine',
    source_state: 'running',
    node: 'node1',
    capacity_bytes: 2 ** 30,
    disk_bytes: null,
    memory_bytes: null,
    sample: null,
    gaps: [],
  }
  const pool = {
    ...guest,
    identity: { source_id: 's1' },
    kind: 'storage',
    name: 'Local pool',
    resource_id: 'storage/node1/local',
    source_state: 'available',
    model: 'Storage',
    disk_bytes: 2 ** 29,
  }
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/health')
      ? [source]
      : url.endsWith('/monitor')
        ? { devices: [guest, pool], synced: source.last_sync }
        : [],
  }))
  const user = userEvent.setup()
  render(<IntegrationCenter />)
  await user.click(await screen.findByRole('button', { name: 'View resources' }))
  expect(await screen.findByText('Local pool')).toBeInTheDocument()
  expect(metricsApi.inventory).not.toHaveBeenCalled()
  expect(screen.getByText(/50.0%/)).toBeInTheDocument()
  await user.type(screen.getByLabelText('Filter Proxmox resources'), '123')
  expect(screen.queryByText('Local pool')).toBeNull()
  await user.click(screen.getByRole('button', { name: /Demo guest/ }))
  expect(screen.getByText('Provisioned disk 1.0 GiB')).toBeInTheDocument()
  expect(await screen.findByText(/Traffic rates require two/)).toBeInTheDocument()
  expect(screen.queryByText('Disconnect site')).toBeNull()
})

it('keeps offline and pending agents visible while collapsing past enrollments', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([])
  const agents = ['Connected', 'Offline', 'Pending', 'Revoked', 'Expired'].map((state) => ({
    id: state,
    label: 'Lab ' + state,
    state,
    targets: {},
    checks: [],
    results: [],
    last_seen: null,
  }))
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/agents') ? agents : [],
  }))
  const user = userEvent.setup()
  render(<IntegrationCenter />)
  const toggle = await screen.findByRole('button', { name: 'Show revoked and expired remote pollers (2)' })
  for (const a of agents.slice(0, 3)) expect(screen.getByText(new RegExp(a.label))).toBeVisible()
  expect(screen.queryByText(/Lab Revoked/)).toBeNull()
  expect(screen.queryByText(/Lab Expired/)).toBeNull()
  await user.click(toggle)
  expect(screen.getByText(/Lab Revoked/)).toBeVisible()
  expect(screen.getByText(/Lab Expired/)).toBeVisible()
  await user.click(toggle)
  expect(screen.queryByText(/Lab Revoked/)).toBeNull()
})

it('counts one device in the singular', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([])
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/agents')
      ? []
      : [
          { id: 'a', label: 'One', count: 1, gaps: 1, last_sync: new Date().toISOString(), capabilities: ['health'] },
          { id: 'b', label: 'Many', count: 5, gaps: 0, last_sync: new Date().toISOString(), capabilities: ['health'] },
        ],
  }))
  render(<IntegrationCenter />)
  expect(await screen.findByText('1 device · 1 with gaps')).toBeInTheDocument()
  expect(screen.getByText('5 devices')).toBeInTheDocument()
})

const recent = () => new Date().toISOString()
const connection = (id: string, more = {}) => ({ id, label: id, provider: 'unifi', mode: 'Local Network', count: 3, gaps: 0, monitor: true, last_sync: recent(), ...more })
const answers = (health: () => unknown, agents: unknown = []) =>
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/health') ? health() : url.endsWith('/agents') ? agents : url.endsWith('/sources') ? { collector_enabled: false } : [],
  }))

it('gives the reason connections did not load, and keeps what it had when a refresh fails', async () => {
  let down = true
  answers(() => { if (down) throw new Error('The database is restarting'); return [connection('North')] })
  const { queryClient } = render(<IntegrationCenter />)
  expect(await screen.findByText(/The database is restarting/)).toBeVisible()
  expect(screen.queryByText(/No services/)).toBeNull()
  down = false
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText('North')).toBeVisible()
  down = true
  await queryClient.refetchQueries({ queryKey: ['integration-health', 'org'] })
  expect(await screen.findByText(/The database is restarting/)).toBeVisible()
  expect(screen.getByText('North')).toBeVisible()
})

it('leaves out kinds of device there are none of', async () => {
  answers(() => [connection('RouterOS', { provider: 'routeros', mode: undefined, count: 0, last_sync: null }), connection('SNMP', { provider: 'snmp', mode: undefined })])
  render(<IntegrationCenter />)
  expect(await screen.findByText('SNMP')).toBeVisible()
  expect(screen.queryByText('RouterOS')).toBeNull()
})

it('heads the page for people who cannot use it', () => {
  role.admin = false
  render(<IntegrationCenter />)
  expect(screen.getByRole('heading', { level: 1, name: 'Connected services' })).toBeVisible()
  expect(screen.getByText(/administrator/)).toBeVisible()
})

it('lets a super admin reach the connection of a cluster that is not monitored', async () => {
  role.root = true
  answers(() => [connection('Lab', { provider: 'proxmox', mode: 'Proxmox VE', monitor: false, managed: true })])
  render(<IntegrationCenter />)
  expect(await screen.findByRole('button', { name: 'Connection settings' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Manage fleet' })).toBeNull()
})

it('shows what needs attention on a remote poller, and the rest on request', async () => {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([{ id: 'd1', hostname: 'edge-1' }, { id: 'd2', hostname: 'edge-2' }] as never)
  const at = recent()
  answers(() => [], [{
    id: 'a', label: 'West', state: 'Connected', interval_seconds: 60, checks: ['dns'], targets: { d1: '192.0.2.1', d2: '192.0.2.2' },
    last_seen: at, queued: 0, dropped: 0, invalid: 0, agent_version: '10.0.0',
    results: [
      { subject: 'snmp:d1', observed_at: at, payload: { state: 'OK' } },
      { subject: 'snmp:d2', observed_at: at, payload: { state: 'UNKNOWN' } },
      { subject: 'check:dns', observed_at: at, payload: { state: 'OK', output: 'all good' } },
    ],
  }])
  render(<IntegrationCenter />)
  expect(await screen.findByText('edge-2')).toBeVisible()
  expect(screen.queryByText('edge-1')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Show all 3 results of West' }))
  expect(screen.getByText('edge-1')).toBeVisible()
  expect(screen.getByText('all good')).toBeVisible()
})

it('draws 50 devices at a time in the picker and refuses more than a poller takes', async () => {
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  const many = Array.from({ length: 120 }, (_, i) => ({ id: 'd' + i, hostname: 'unit-' + i, ip_address: '192.0.2.' + i, model: null }))
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue(many as never)
  answers(() => [])
  const user = userEvent.setup()
  render(<IntegrationCenter />)
  await user.click(await screen.findByRole('button', { name: 'Enroll remote poller' }))
  await screen.findByText('unit-0')
  expect(screen.getAllByText(/^unit-/)).toHaveLength(50)
  await user.click(screen.getByRole('checkbox', { name: 'Select all 120' }))
  expect(screen.getByText(/up to 100 devices/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Generate pairing code' })).toBeDisabled()
})
