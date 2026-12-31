import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, within } from '@/test/test-utils'
import { ChecksPage } from '@/components/checks/ChecksPage'
import { api, metricsApi } from '@/lib/api'

const who = vi.hoisted(() => ({ role: 'tenant_admin', tenant: 'org' as string | null, selected: null as string | null }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { tenant_id: who.tenant, role: who.role } }),
  isSuperAdmin: () => who.role === 'super_admin',
  isTenantAdmin: () => who.role === 'tenant_admin' || who.role === 'super_admin',
}))
vi.mock('@/lib/store', () => ({ useUIStore: (pick: (s: object) => unknown) => pick({ selectedTenantId: who.selected }) }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))
afterEach(() => {
  vi.restoreAllMocks()
  Object.assign(who, { role: 'tenant_admin', tenant: 'org', selected: null })
})

const AGENT = '00000000-0000-4000-8000-000000000001'
const OLD = '00000000-0000-4000-8000-000000000002'
const NEW = '00000000-0000-4000-8000-000000000003'
const at = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
const places = [
  { id: null, name: 'TOD server', kinds: ['ping', 'dns', 'http', 'tcp', 'certificate'] },
  { id: AGENT, name: 'branch-agent', kinds: ['http', 'tcp'] },
  { id: NEW, name: 'new-agent', kinds: null },
]
const place = (more: object) => ({ id: null, name: 'TOD server', state: 'passing', latest: 'ok', at: at(1), latency_ms: 12, failures: 0, ...more })
const check = (name: string, more: object = {}) => ({
  id: 'c-' + name, name, kind: 'http', target: 'https://www.example.net/', port: null, options: { method: 'GET' },
  interval_s: 60, timeout_s: 5, from_server: true, agents: [], failing_after: 2, min_vantages: 1, device_id: null, enabled: true,
  verdict: { state: 'passing', since: at(90), places: [place({})] },
  ...more,
})
const fleet = [
  { id: 'd2', tenant_id: 'org', hostname: 'edge-2', ip_address: '192.0.2.2' },
  { id: 'd1', tenant_id: 'org', hostname: 'core-1', ip_address: '192.0.2.1' },
]

function serve(items: unknown[], more: { results?: unknown[]; fail?: boolean } = {}) {
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue(fleet as never)
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (more.fail) throw new Error('down')
    if (url.endsWith('/places')) return { data: { items: places } }
    if (url.endsWith('/results')) return { data: { items: more.results ?? [] } }
    return { data: { items } }
  })
}
const row = async (name: string) => (await screen.findByRole('rowheader', { name })).closest('tr') as HTMLElement

it('lists checks worst first, each state as a word, and never works out a verdict itself', async () => {
  const get = serve([
    check('web', { device_id: 'd1' }),
    check('dns', { kind: 'dns', target: 'www.example.net', options: { server: '192.0.2.53', record: 'AAAA' }, verdict: { state: 'unknown', since: null, places: [place({ state: 'silent', latest: null, at: null, latency_ms: null })] } }),
    check('mail', { kind: 'tcp', target: 'mail.example.net', port: 25, agents: [AGENT], verdict: { state: 'partial', since: at(5), places: [place({}), place({ id: AGENT, name: 'branch-agent', state: 'failing', latest: 'fail', at: at(2), latency_ms: null, failures: 3 })] } }),
    check('shop', { kind: 'certificate', target: 'shop.example.net', port: 443, verdict: { state: 'failing', since: at(30), places: [place({ state: 'failing', latest: 'fail', failures: 4 })] } }),
    check('old', { enabled: false, verdict: null }),
  ])
  render(<ChecksPage />)
  const table = await screen.findByRole('table', { name: 'Checks' })
  expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['State', 'Check', 'Kind and target', 'From', 'Last result', 'Actions'])
  expect(within(table).getAllByRole('rowheader').map((h) => h.textContent)).toEqual(['shop', 'mail', 'dns', 'web', 'old'])
  expect(within(await row('shop')).getByText('Failing')).toBeInTheDocument()
  expect(await row('shop')).toHaveTextContent('Certificate · shop.example.net:443')
  expect(within(await row('mail')).getByText('Partial')).toBeInTheDocument()
  expect(await row('mail')).toHaveTextContent('TCP · mail.example.net:25')
  expect(await row('mail')).toHaveTextContent('Failing from branch-agent')
  expect(within(await row('dns')).getByText('Unknown')).toBeInTheDocument()
  expect(await row('dns')).toHaveTextContent('DNS AAAA · www.example.net via 192.0.2.53')
  expect(await row('dns')).toHaveTextContent('No result yet')
  expect(within(await row('web')).getByText('Passing')).toBeInTheDocument()
  expect(await row('web')).toHaveTextContent(/HTTP · https:\/\/www\.example\.net\/.*TOD server.*12 ms/)
  // The device is found by name in the inventory.
  expect(await within(await row('web')).findByText('core-1')).toBeInTheDocument()
  // A disabled check has no verdict. It is off, which is not passing and not unknown.
  expect(within(await row('old')).getByText('Off')).toBeInTheDocument()
  expect(within(await row('old')).queryByText(/Passing|Unknown|Failing/)).toBeNull()
  expect(get).toHaveBeenCalledWith('/api/tenants/org/checks')
  expect(get).not.toHaveBeenCalledWith(expect.stringMatching(/results/), expect.anything())
})

it('shows each place in words, and a silent place never reads as a failure', async () => {
  serve(
    [
      check('web', {
        agents: [AGENT, OLD, NEW],
        verdict: {
          state: 'partial', since: at(5),
          places: [
            place({ state: 'failing', latest: 'fail', at: at(1), latency_ms: null, failures: 3 }),
            place({ id: AGENT, name: 'branch-agent', state: 'silent', latest: 'error', at: at(1), latency_ms: null }),
            place({ id: OLD, name: 'old-agent', state: 'silent', latest: 'unsupported', at: at(1), latency_ms: null }),
            place({ id: NEW, name: 'new-agent', state: 'silent', latest: null, at: null, latency_ms: null }),
            place({ id: 'x', name: 'quiet-agent', state: 'silent', latest: 'fail', at: at(600), latency_ms: null }),
            place({ id: 'y', name: 'good-agent', state: 'passing', latest: 'ok', at: at(1), latency_ms: 31 }),
          ],
        },
      }),
    ],
    {
      results: [
        { at: at(1), vantage_id: null, state: 'fail', latency_ms: null, loss_pct: 100, detail: { error: 'timeout <b>' } },
        { at: at(2), vantage_id: AGENT, state: 'ok', latency_ms: 20, loss_pct: 0, detail: { status: 200 } },
        { at: at(3), vantage_id: 'gone', state: 'error', latency_ms: null, loss_pct: null, detail: null },
      ],
    },
  )
  const user = userEvent.setup()
  render(<ChecksPage />)
  const open = await screen.findByRole('button', { name: 'Details for web' })
  expect(open).toHaveAttribute('aria-expanded', 'false')
  await user.click(open)
  expect(open).toHaveAttribute('aria-expanded', 'true')
  const by = within(await screen.findByRole('table', { name: 'web by place' }))
  const line = (name: string) => by.getByRole('rowheader', { name }).closest('tr')!
  expect(line('TOD server')).toHaveTextContent('Failing · 3 failures in a row')
  expect(line('branch-agent')).toHaveTextContent('Could not run from here')
  expect(line('old-agent')).toHaveTextContent('This place cannot run this kind')
  expect(line('new-agent')).toHaveTextContent('No result yet')
  expect(line('quiet-agent')).toHaveTextContent(/^quiet-agentNo result since /)
  expect(line('good-agent')).toHaveTextContent(/Passing.*31 ms/)
  for (const quiet of ['branch-agent', 'old-agent', 'new-agent', 'quiet-agent']) expect(line(quiet)).not.toHaveTextContent(/Fail/)

  const recent = within(await screen.findByRole('table', { name: 'Recent results for web' }))
  const lines = recent.getAllByRole('row').slice(1).map((r) => r.textContent)
  expect(lines[0]).toMatch(/TOD server.*Failed.*100%.*error: timeout <b>/)
  expect(lines[1]).toMatch(/branch-agent.*Passed.*20 ms.*0%.*status: 200/)
  expect(lines[2]).toMatch(/A removed remote poller.*Could not run from here/)
  expect(document.querySelector('b')).toBeNull()
})

it('tells loading failure from no checks, and offers changes only to administrators', async () => {
  const get = serve([], { fail: true })
  const broken = render(<ChecksPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Checks could not be read.')
  expect(screen.queryByText(/No checks yet/)).toBeNull()
  get.mockImplementation(async (url) => ({ data: { items: url.endsWith('/places') ? places : [check('web')] } }))
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('rowheader', { name: 'web' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add check' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Edit web' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Delete web' })).toBeInTheDocument()
  broken.unmount()

  serve([])
  const empty = render(<ChecksPage />)
  expect(await screen.findByText(/No checks yet/)).toBeInTheDocument()
  empty.unmount()

  who.role = 'viewer'
  serve([check('web')])
  const viewer = render(<ChecksPage />)
  await screen.findByRole('rowheader', { name: 'web' })
  expect(screen.queryByRole('button', { name: /Add check|Edit web|Delete web/ })).toBeNull()
  expect(screen.getByRole('button', { name: 'Details for web' })).toBeInTheDocument()
  viewer.unmount()

  Object.assign(who, { role: 'super_admin', tenant: null, selected: null })
  const asked = serve([check('web')])
  // The same spy served the earlier renders in this test.
  asked.mockClear()
  const root = render(<ChecksPage />)
  expect(screen.getByText('Choose an organization to see its checks.')).toBeInTheDocument()
  expect(asked).not.toHaveBeenCalled()
  root.unmount()
  who.selected = 'other'
  render(<ChecksPage />)
  await screen.findByRole('rowheader', { name: 'web' })
  expect(asked).toHaveBeenCalledWith('/api/tenants/other/checks')
})

it('offers only kinds a chosen place can run, shows only that kind\'s fields, and sends nothing else', async () => {
  serve([])
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
  const user = userEvent.setup()
  render(<ChecksPage />)
  await user.click(await screen.findByRole('button', { name: 'Add check' }))
  const form = within(await screen.findByRole('dialog', { name: 'Add check' }))
  const kind = form.getByLabelText('Kind') as HTMLSelectElement
  // No place lists traceroute, so it is not offered.
  expect([...kind.options].map((o) => o.textContent)).toEqual(['Ping', 'DNS', 'HTTP', 'TCP', 'Certificate'])
  expect(form.getByLabelText('TOD server')).toBeChecked()
  expect(form.getByLabelText('new-agent')).toBeDisabled()
  expect(form.getByText('Not reported yet; update the remote poller (the TOD agent program)')).toBeInTheDocument()
  expect(form.getByText('A check with no device shows its state here but raises no alert.')).toBeInTheDocument()
  expect(form.getByText('An organization can have 200 checks. One remote poller can run 100.')).toBeInTheDocument()

  // Ping: a target and no port. The agent cannot ping.
  expect(form.getByLabelText('Address or DNS name')).toBeInTheDocument()
  expect(form.queryByLabelText(/Port/)).toBeNull()
  expect(form.getByLabelText('branch-agent')).toBeDisabled()
  expect(form.getByText('Cannot run ping checks')).toBeInTheDocument()

  await user.selectOptions(kind, 'tcp')
  expect(form.getByLabelText('Port')).toBeRequired()
  expect(form.getByLabelText('branch-agent')).toBeEnabled()
  await user.click(form.getByLabelText('branch-agent'))
  await user.click(form.getByLabelText('TOD server'))
  // Only the agent is chosen now, and it runs HTTP and TCP only.
  expect([...kind.options].map((o) => o.textContent)).toEqual(['HTTP', 'TCP'])

  await user.selectOptions(kind, 'http')
  expect(form.queryByLabelText('Port')).toBeNull()
  await user.type(form.getByLabelText('Name'), 'shop front')
  await user.type(form.getByLabelText('URL'), 'https://shop.example.net/health')
  await user.selectOptions(form.getByLabelText('Method'), 'HEAD')
  await user.type(form.getByLabelText('Expected status (optional)'), '200')
  await user.click(form.getByLabelText('Device (optional)'))
  expect(form.getAllByRole('option').filter((o) => o.closest('[role=listbox]')).map((o) => o.textContent)).toEqual(['core-1192.0.2.1', 'edge-2192.0.2.2'])
  await user.click(form.getByRole('option', { name: /core-1/ }))
  await user.click(form.getByRole('button', { name: 'Add check' }))
  await vi.waitFor(() =>
    expect(post).toHaveBeenCalledWith('/api/tenants/org/checks', {
      name: 'shop front', kind: 'http', target: 'https://shop.example.net/health', port: null,
      options: { method: 'HEAD', status: 200 },
      interval_s: 60, timeout_s: 5, from_server: false, agents: [AGENT], failing_after: 2, min_vantages: 1,
      device_id: 'd1', enabled: true,
    }),
  )
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('edits a check with its own values, shows what the server refuses, and deletes after asking', async () => {
  serve([check('dns', { kind: 'dns', target: 'www.example.net', options: { server: '192.0.2.53', record: 'AAAA' }, interval_s: 300, agents: ['gone'] })])
  const put = vi
    .spyOn(api, 'put')
    .mockRejectedValueOnce({ response: { status: 422, data: { detail: 'Enter the DNS server as an IP address.' } } })
    .mockRejectedValueOnce(new Error('Network Error'))
    .mockResolvedValue({ data: {} })
  const remove = vi.spyOn(api, 'delete').mockResolvedValue({ data: null })
  const user = userEvent.setup()
  render(<ChecksPage />)
  await user.click(await screen.findByRole('button', { name: 'Edit dns' }))
  const form = within(await screen.findByRole('dialog', { name: 'Edit check' }))
  expect(form.getByLabelText('Kind')).toHaveValue('dns')
  expect(form.getByLabelText('Name to look up')).toHaveValue('www.example.net')
  expect(form.getByLabelText('DNS server address')).toHaveValue('192.0.2.53')
  expect(form.getByLabelText('Record type')).toHaveValue('AAAA')
  expect(form.getByLabelText('Run every (seconds)')).toHaveValue(300)
  expect(form.getByText('A remote poller this check ran from was removed. Saving leaves it out.')).toBeInTheDocument()
  await user.click(form.getByRole('button', { name: 'Save' }))
  expect(await form.findByRole('alert')).toHaveTextContent('Enter the DNS server as an IP address.')
  await user.click(form.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(form.getByRole('alert')).toHaveTextContent('TOD did not answer. The change may not have been saved. Try again.'))
  await user.click(form.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() =>
    expect(put).toHaveBeenLastCalledWith('/api/tenants/org/checks/c-dns', expect.objectContaining({
      kind: 'dns', target: 'www.example.net', port: null, options: { server: '192.0.2.53', record: 'AAAA' }, interval_s: 300, agents: [],
    })),
  )
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

  await user.click(screen.getByRole('button', { name: 'Delete dns' }))
  const ask = within(await screen.findByRole('dialog', { name: 'Delete check' }))
  expect(ask.getByText('This deletes dns and its stored results. It cannot be undone.')).toBeInTheDocument()
  expect(ask.getByRole('button', { name: 'Cancel' })).toHaveFocus()
  await user.click(ask.getByRole('button', { name: 'Cancel' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Delete dns' })).toHaveFocus())
  expect(remove).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Delete dns' }))
  await user.click(within(await screen.findByRole('dialog', { name: 'Delete check' })).getByRole('button', { name: 'Delete check' }))
  await vi.waitFor(() => expect(remove).toHaveBeenCalledWith('/api/tenants/org/checks/c-dns'))
})
