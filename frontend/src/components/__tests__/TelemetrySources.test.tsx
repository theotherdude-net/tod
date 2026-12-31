import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { TelemetrySources } from '@/components/fleet/TelemetrySources'
import { api, metricsApi } from '@/lib/api'

const role = vi.hoisted(() => ({ root: false, admin: true }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { tenant_id: 'org' } }),
  isSuperAdmin: () => role.root,
  // The server lets tenant admins and above change retention.
  isTenantAdmin: () => role.admin || role.root,
}))
afterEach(() => {
  vi.restoreAllMocks()
  role.root = false
  role.admin = true
})

const now = Date.now()
const row = (source: string, more = {}) => ({
  source,
  state: 'not_configured',
  bindings: 0,
  last_event: null,
  events_today: 0,
  events_yesterday: 0,
  dropped_24h: 0,
  storage_bytes: 0,
  storage_limit: 2147483648,
  retention_days: 30,
  ...more,
})
const health = (more = {}) => ({
  items: [
    row('syslog', {
      state: 'receiving',
      bindings: 2,
      last_event: new Date(now - 60000).toISOString(),
      events_today: 1234,
      events_yesterday: 5,
      dropped_24h: 15,
      storage_bytes: 1048576,
    }),
    row('trap', { state: 'listening', bindings: 1 }),
  ],
  gaps: [],
  next: null,
  as_of: new Date(now).toISOString(),
  collector_enabled: true,
  collector_seen: new Date(now - 20000).toISOString(),
  ...more,
})

it('shows nothing while the collector is off', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: health({ collector_enabled: false }) })
  const { container } = render(<TelemetrySources tenant="org" />)
  await vi.waitFor(() => expect(get).toHaveBeenCalledWith('/api/tenants/org/telemetry/sources'))
  expect(container).toBeEmptyDOMElement()
  expect(get).toHaveBeenCalledTimes(1)
})

it('tells the three states apart and says what cannot be measured', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({
    data: health({
      items: [...health().items.slice(0, 1), row('trap', { state: 'listening', bindings: 1 })],
      collector_seen: new Date(now - 600000).toISOString(),
    }),
  })
  render(<TelemetrySources tenant="org" />)
  const syslog = (await screen.findByRole('heading', { name: 'Syslog' })).closest('article')!
  expect(within(syslog).getByText('Receiving')).toBeInTheDocument()
  expect(within(syslog).getByText(/1,234 today/)).toBeInTheDocument()
  expect(within(syslog).getByText(/15 dropped in 24 hours/)).toBeInTheDocument()
  expect(within(syslog).getByText(/1\.0 MiB of 2\.0 GiB/)).toBeInTheDocument()
  const traps = screen.getByRole('heading', { name: 'SNMP traps' }).closest('article')!
  expect(within(traps).getByText('Listening')).toBeInTheDocument()
  expect(within(traps).getByText('Nothing received yet')).toBeInTheDocument()
  expect(within(traps).queryByText(/dropped/)).toBeNull()
  expect(screen.getByText(/lost on the network .* cannot be counted/)).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('No collector report since')
})

it('names a source with no assigned sender as not configured', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: health({ items: [row('syslog'), row('trap')] }) })
  render(<TelemetrySources tenant="org" />)
  expect(await screen.findAllByText('Not configured')).toHaveLength(2)
  expect(screen.queryByRole('alert')).toBeNull()
})

it('asks before a shorter retention deletes stored events', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: health() })
  const put = vi
    .spyOn(api, 'put')
    .mockRejectedValueOnce({
      isAxiosError: true,
      response: {
        status: 409,
        data: { detail: { message: 'x', rows: 40, before: '2026-12-17' } },
      },
    })
    .mockResolvedValue({ data: { source: 'syslog', days: 7 } })
  const user = userEvent.setup()
  render(<TelemetrySources tenant="org" />)
  const syslog = (await screen.findByRole('heading', { name: 'Syslog' })).closest('article')!
  await user.click(within(syslog).getByRole('button', { name: 'Retention' }))
  const days = screen.getByLabelText('Days to keep syslog events')
  expect(days).toHaveValue(30)
  await user.clear(days)
  await user.type(days, '7')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This deletes about 40 stored events received before 2026-12-17. It cannot be undone.',
  )
  expect(put).toHaveBeenLastCalledWith('/api/tenants/org/telemetry/retention/syslog', {
    days: 7,
    confirm: false,
  })
  await user.click(screen.getByRole('button', { name: 'Delete and save' }))
  expect(put).toHaveBeenLastCalledWith('/api/tenants/org/telemetry/retention/syslog', {
    days: 7,
    confirm: true,
  })
  await vi.waitFor(() => expect(screen.queryByLabelText('Days to keep syslog events')).toBeNull())
})

it('lets a super admin assign and remove an unmatched sender, and nobody else', async () => {
  const unmatched = {
    items: [
      { address: '192.0.2.77', listener: 'syslog', reason: 'unknown', count: 4, last_seen: new Date(now).toISOString() },
    ],
    bindings: [
      { id: 'b1', tenant_id: 'org', device_id: 'd1', listener: 'trap', address: '192.0.2.50' },
      { id: 'b2', tenant_id: 'other', device_id: 'd9', listener: 'trap', address: '192.0.2.51' },
    ],
  }
  const get = vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.endsWith('/unmatched') ? unmatched : health(),
  }))
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([
    { id: 'd1', hostname: 'core-1', ip_address: '192.0.2.1' },
    { id: 'd2', hostname: 'edge-2', ip_address: '192.0.2.2' },
  ] as never)
  const { unmount } = render(<TelemetrySources tenant="org" />)
  await screen.findByRole('heading', { name: 'Syslog' })
  expect(screen.queryByText('192.0.2.77')).toBeNull()
  expect(get.mock.calls.map(([url]) => url)).not.toContain('/api/telemetry/unmatched')
  unmount()

  role.root = true
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { id: 'b3' } })
  const remove = vi.spyOn(api, 'delete').mockResolvedValue({ data: null })
  const user = userEvent.setup()
  render(<TelemetrySources tenant="org" />)
  expect(await screen.findByText('192.0.2.77')).toBeInTheDocument()
  // The device name comes from a separate inventory request.
  expect(await screen.findByText(/core-1/)).toBeInTheDocument()
  expect(screen.queryByText('192.0.2.51')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Assign 192.0.2.77' }))
  expect(screen.getByText(/An address cannot prove who sent a packet/)).toBeInTheDocument()
  await user.type(screen.getByLabelText('Device'), 'edge{Enter}')
  await user.click(screen.getByRole('button', { name: 'Assign sender' }))
  expect(post).toHaveBeenCalledWith('/api/telemetry/bindings', {
    tenant_id: 'org',
    device_id: 'd2',
    listener: 'syslog',
    address: '192.0.2.77',
  })
  await user.click(screen.getByRole('button', { name: 'Remove 192.0.2.50 trap' }))
  await user.click(screen.getByRole('button', { name: 'Remove assignment' }))
  expect(remove).toHaveBeenCalledWith('/api/telemetry/bindings/b1')
})

it('shows traffic flows as a source and lets a super admin assign a flow sender', async () => {
  role.root = true
  const unmatched = {
    items: [
      { address: '192.0.2.88', listener: 'netflow', reason: 'unknown', count: 9, last_seen: new Date(now).toISOString() },
      { address: '192.0.2.89', listener: 'agent-7', reason: 'unknown', count: 1, last_seen: new Date(now).toISOString() },
      { address: '192.0.2.90', listener: 'sflow', reason: 'unknown', count: 2, last_seen: new Date(now).toISOString() },
    ],
    bindings: [],
  }
  const flow = row('flow', { state: 'receiving', bindings: 1, last_event: new Date(now - 60000).toISOString(), events_today: 4000 })
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: String(url).endsWith('/unmatched') ? unmatched : health({ items: [...health().items, flow] }),
  }))
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([{ id: 'd1', hostname: 'edge-1', ip_address: '192.0.2.88' }] as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { id: 'b9' } })
  const user = userEvent.setup()
  render(<TelemetrySources tenant="org" />)
  expect(await screen.findByRole('heading', { name: 'Logs, traps and flows' })).toBeInTheDocument()
  const flows = screen.getByRole('heading', { name: 'Traffic flows' }).closest('article')!
  expect(within(flows).getByText(/Last export/)).toBeInTheDocument()
  expect(within(flows).getByText(/4,000 rows today/)).toBeInTheDocument()
  // A sender on a listener that cannot be assigned here has no button.
  expect(screen.queryByRole('button', { name: 'Assign 192.0.2.89' })).toBeNull()
  // sFlow can be assigned, and the dialog says how far it was tested.
  await user.click(await screen.findByRole('button', { name: 'Assign 192.0.2.90' }))
  expect(await screen.findByText(/sFlow is decoded to the specification and was not checked against a real device/)).toBeInTheDocument()
  await user.keyboard('{Escape}')
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Assign 192.0.2.90' })).toHaveFocus())
  await user.click(await screen.findByRole('button', { name: 'Assign 192.0.2.88' }))
  expect(screen.queryByText(/not checked against a real device/)).toBeNull()
  await user.type(await screen.findByLabelText('Device'), 'edge-1{Enter}')
  await user.click(screen.getByRole('button', { name: /Assign|Save/ }))
  await vi.waitFor(() =>
    expect(post).toHaveBeenCalledWith('/api/telemetry/bindings', {
      tenant_id: 'org', device_id: 'd1', listener: 'netflow', address: '192.0.2.88',
    }),
  )
  await user.click(within(flows).getByRole('button', { name: 'Retention' }))
  expect(await screen.findByLabelText('Days to keep flows')).toHaveValue(30)
})

it('says when source health cannot be read, and when what is shown is old', async () => {
  const get = vi.spyOn(api, 'get').mockRejectedValue(new Error('down'))
  const first = render(<TelemetrySources tenant="org" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Log, trap and flow status could not be read.')
  expect(screen.queryByText('Receiving')).toBeNull()
  first.unmount()

  get.mockResolvedValue({ data: health() })
  const { queryClient } = render(<TelemetrySources tenant="org" />)
  expect(await screen.findByText('Receiving')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
  get.mockRejectedValue(new Error('down'))
  await queryClient.refetchQueries({ queryKey: ['telemetry-sources', 'org'] })
  // The last answer stays, marked with its age.
  expect(await screen.findByRole('alert')).toHaveTextContent(/^Could not refresh\. Showing what TOD reported at .+\.$/)
  expect(screen.getByText('Receiving')).toBeInTheDocument()
})

it('offers retention only to roles the server accepts, and names each button by its source', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: health() })
  const admin = render(<TelemetrySources tenant="org" />)
  const syslog = (await screen.findByRole('heading', { name: 'Syslog' })).closest('article')!
  expect(within(syslog).getByRole('button', { name: 'Retention' })).toHaveAccessibleDescription('Syslog')
  admin.unmount()

  role.admin = false
  render(<TelemetrySources tenant="org" />)
  await screen.findByRole('heading', { name: 'Syslog' })
  expect(screen.queryByRole('button', { name: 'Retention' })).toBeNull()
  expect(screen.getAllByText(/kept 30 days/)).toHaveLength(2)
})

it('does not blame the fields when TOD gave no answer, and marks the deleting step', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: health() })
  const put = vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('Network Error'))
  const user = userEvent.setup()
  render(<TelemetrySources tenant="org" />)
  const syslog = (await screen.findByRole('heading', { name: 'Syslog' })).closest('article')!
  await user.click(within(syslog).getByRole('button', { name: 'Retention' }))
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('TOD did not answer. The change may not have been saved. Try again.')
  put.mockRejectedValueOnce({ response: { status: 409, data: { detail: { message: 'x', rows: 40, before: '2026-12-17' } } } })
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('button', { name: 'Delete and save' })).toHaveClass('text-error')
})

it('lists devices by name in the assign dialog and says when they are loading or failed', async () => {
  role.root = true
  const unmatched = {
    items: [{ address: '192.0.2.77', listener: 'syslog', reason: 'unknown', count: 4, last_seen: new Date(now).toISOString() }],
    bindings: [],
  }
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/unmatched') ? unmatched : health() }))
  let answer!: (devices: unknown) => void
  const inventory = vi.spyOn(metricsApi, 'inventory').mockReturnValue(new Promise((done) => (answer = done)) as never)
  const user = userEvent.setup()
  const loading = render(<TelemetrySources tenant="org" />)
  await user.click(await screen.findByRole('button', { name: 'Assign 192.0.2.77' }))
  expect(screen.getByText('Loading devices…')).toBeInTheDocument()
  answer([
    { id: 'd2', hostname: 'edge-2', ip_address: '192.0.2.2' },
    { id: 'd1', hostname: 'core-1', ip_address: '192.0.2.1' },
  ])
  await waitFor(() => expect(screen.queryByText('Loading devices…')).toBeNull())
  await user.click(screen.getByLabelText('Device'))
  expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['core-1192.0.2.1', 'edge-2192.0.2.2'])
  expect(screen.queryByText('Loading devices…')).toBeNull()
  loading.unmount()

  inventory.mockRejectedValue(new Error('down'))
  render(<TelemetrySources tenant="org" />)
  await user.click(await screen.findByRole('button', { name: 'Assign 192.0.2.77' }))
  expect(await screen.findByText('Devices could not be loaded.')).toBeInTheDocument()
  inventory.mockResolvedValue([{ id: 'd1', hostname: 'core-1', ip_address: '192.0.2.1' }] as never)
  await user.click(screen.getByRole('button', { name: 'Load devices again' }))
  await user.click(screen.getByLabelText('Device'))
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1))
  expect(screen.queryByText('Devices could not be loaded.')).toBeNull()
})

it('names the organization a sender will belong to, in the sentence and on the button', async () => {
  role.root = true
  const unmatched = {
    items: [{ address: '192.0.2.77', listener: 'syslog', reason: 'unknown', count: 4, last_seen: new Date(now).toISOString() }],
    bindings: [],
  }
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/unmatched') ? unmatched : health() }))
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([
    { id: 'd1', tenant_id: 'org', tenant_name: 'Example Networks', hostname: 'core-1', ip_address: '192.0.2.1' },
  ] as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { id: 'b3' } })
  const user = userEvent.setup()
  render(<TelemetrySources tenant="org" />)
  await user.click(await screen.findByRole('button', { name: 'Assign 192.0.2.77' }))
  expect(await screen.findByText(/Everything this address sends to the syslog listener will belong to Example Networks\./)).toBeInTheDocument()
  expect(screen.queryByText(/this organization/)).toBeNull()
  await user.type(screen.getByLabelText('Device'), 'core{Enter}')
  await user.click(screen.getByRole('button', { name: 'Assign to Example Networks' }))
  expect(post).toHaveBeenCalledWith('/api/telemetry/bindings', expect.objectContaining({ tenant_id: 'org', device_id: 'd1' }))
})

it('tells people who cannot assign a sender whom to ask', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: health() })
  const other = render(<TelemetrySources tenant="org" />)
  await userEvent.click(await screen.findByText('RouterOS setup commands'))
  expect(screen.getByText(/then ask a TOD administrator to assign the sender\./)).toBeInTheDocument()
  expect(screen.queryByText(/assign the sender above/)).toBeNull()
  other.unmount()

  role.root = true
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/unmatched') ? { items: [], bindings: [] } : health() }))
  render(<TelemetrySources tenant="org" />)
  await userEvent.click(await screen.findByText('RouterOS setup commands'))
  expect(screen.getByText(/then assign the sender above\./)).toBeInTheDocument()
})

it('draws 50 senders at a time and finds the others by address or device', async () => {
  role.root = true
  const bindings = Array.from({ length: 120 }, (_, i) => ({ id: 'b' + i, tenant_id: 'org', device_id: 'd' + i, listener: 'syslog', address: '192.0.2.' + i }))
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/unmatched') ? { items: [], bindings } : health() }))
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue(bindings.map((b, i) => ({ id: b.device_id, hostname: 'unit-' + i + '-end', ip_address: b.address })) as never)
  render(<TelemetrySources tenant="org" />)
  expect(await screen.findByText('Every sender is assigned.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Remove / })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Show 120 assigned senders' }))
  expect(await screen.findByText(/unit-0-end/)).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Remove / })).toHaveLength(50)
  await userEvent.type(screen.getByRole('searchbox', { name: 'Find a sender' }), 'unit-119-end')
  expect(await screen.findByText('192.0.2.119')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Remove / })).toHaveLength(1)
})

it('shows five senders to assign at first, and the rest when asked', async () => {
  role.root = true
  const items = Array.from({ length: 40 }, (_, i) => ({ address: '198.51.100.' + i, listener: 'syslog', reason: 'unknown', count: 1, last_seen: new Date(now).toISOString() }))
  const get = vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/unmatched') ? { items, bindings: [] } : health() }))
  render(<TelemetrySources tenant="org" />)
  const more = await screen.findByRole('button', { name: 'Show all 40 senders' })
  expect(screen.getAllByRole('button', { name: /^Assign / })).toHaveLength(5)
  expect(get).toHaveBeenCalledWith('/api/telemetry/unmatched', { params: { tenant_id: 'org' } })
  await userEvent.click(more)
  expect(screen.getAllByRole('button', { name: /^Assign / })).toHaveLength(40)
  expect(screen.queryByRole('button', { name: /^Show all/ })).toBeNull()
})
