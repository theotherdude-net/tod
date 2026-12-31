// Pins what the fleet workspace renders, requests and stores, so that moving
// its parts between files can be checked against fixed behaviour.
import type { ReactNode } from 'react'
import { it, expect, vi, beforeEach, afterEach, describe } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import {
  metricsApi,
  api,
  type FleetWorkspace,
  type FleetDevice,
  type FleetPage,
  type WorkspaceOptions,
  type InterfaceMetricPoint,
} from '@/lib/api'
import { alertsApi, type AlertEvent } from '@/lib/alertsApi'
import { useUIStore } from '@/lib/store'
import { formatBps } from '@/lib/formatBps'
import { FleetHome } from '../fleet/Workspace'

// The UI store binds to storage when it is first imported, so this comes first.
const saved = vi.hoisted(() => {
  const map = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, String(v)),
    removeItem: (k: string) => void map.delete(k),
  })
  return map
})
type User = { id: string; tenant_id: string | null }
const who = vi.hoisted(() => ({
  user: { id: 'u1', tenant_id: 'tenant' } as { id: string; tenant_id: string | null } | null,
  admin: false,
  write: true,
}))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: who.user }),
  isSuperAdmin: () => who.admin,
  canWrite: () => who.write,
}))
vi.mock('@/lib/utils', async (original) => ({
  ...(await original<typeof import('@/lib/utils')>()),
  formatDateTime: (v: unknown) => '[' + String(v) + ']',
  relativeTime: (v: unknown) => '(' + String(v) + ' ago)',
  timeZone: 'TZ',
}))
vi.mock('@/components/dashboard/EventsTimeline', () => ({
  EventsTimeline: (p: { tenantId: string; isSuperAdmin: boolean }) => (
    <div data-testid="events" data-tenant={p.tenantId} data-super={String(p.isSuperAdmin)} />
  ),
}))
vi.mock('../fleet/ProxmoxResources', () => ({
  ProxmoxHistory: ({ url }: { url: string }) => <div data-testid="proxmox" data-url={url} />,
}))
vi.mock('@/components/monitoring/TrafficChart', () => ({
  TrafficChart: (p: { data: unknown[]; interfaceName: string; hourEnding: number }) => (
    <div
      data-testid="chart"
      data-interface={p.interfaceName}
      data-points={p.data.length}
      data-hour={typeof p.hourEnding}
    />
  ),
}))
const navigate = vi.fn()
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Link: ({
    children,
    to,
    search,
    params,
    ...rest
  }: {
    children: ReactNode
    to: string
    search?: unknown
    params?: unknown
    className?: string
  }) => (
    <a
      href={to}
      data-search={search ? JSON.stringify(search) : undefined}
      data-params={params ? JSON.stringify(params) : undefined}
      {...rest}
    >
      {children}
    </a>
  ),
}))

const device = (id: string, more: Partial<FleetDevice>): FleetDevice => ({
  id,
  hostname: id,
  ip_address: '192.0.2.1',
  status: 'online',
  model: null,
  last_seen: '2026-01-01T09:00:00Z',
  uptime_seconds: null,
  last_cpu_load: null,
  last_memory_used_pct: null,
  latitude: null,
  longitude: null,
  tenant_id: 'tenant',
  tenant_name: 'Example Org',
  client_count: null,
  avg_signal: null,
  cpe_signal: null,
  ap_hostname: null,
  device_type: 'routeros',
  ...more,
})
const gw = device('gw', {
  hostname: 'gateway-1',
  site_name: 'North',
  uptime_seconds: 200000,
  last_cpu_load: 7,
  last_memory_used_pct: 41,
})
const sw = device('sw', {
  hostname: 'switch-1',
  ip_address: '192.0.2.2',
  device_type: 'snmp',
  status: 'offline',
  upstream_id: 'gw',
  relationship: 'Uplink',
  last_seen: '2026-01-01T08:00:00Z',
  uptime_seconds: 4000,
  site_name: 'North',
})
const ap = device('ap', {
  hostname: 'ap-1',
  ip_address: '192.0.2.3',
  device_type: 'snmp',
  unifi_linked: true,
  model: 'U6 Pro',
  stale: true,
  relationship: 'Upstream',
})
const mt = device('mt', {
  hostname: 'core-2',
  ip_address: '192.0.2.4',
  in_maintenance: true,
  relationship: 'Wireless link',
})
const pve = device('pve', {
  hostname: 'hv-1',
  ip_address: '192.0.2.5',
  device_type: 'proxmox',
  model: 'Proxmox Node',
  last_seen: null,
})
const usw = device('usw', { hostname: 'usw-1', unifi_linked: true, model: 'USW-24' })
const udm = device('udm', { hostname: 'udm-1', unifi_linked: true, model: 'UDM Pro' })
const vm = device('vm', { hostname: 'vm-1', device_type: 'proxmox', model: 'QEMU guest' })
const other = device('other', { hostname: 'ups-1', device_type: 'generic' })

const page = <T,>(items: T[], more: Partial<FleetPage<T>> = {}): FleetPage<T> => ({
  items,
  page: 0,
  pages: 1,
  total: items.length,
  ...more,
})
function index(over: Partial<FleetWorkspace> = {}): FleetWorkspace {
  return {
    total: 12,
    issues: 2,
    online: 9,
    maintenance: 1,
    stale: 1,
    downstream_issues: 2,
    groups: {
      MikroTik: { example: gw, count: 5, issues: 0, online: 4 },
      SNMP: { example: sw, count: 1, issues: 1 },
      UniFi: { example: ap, count: 3, issues: 0, maintenance: 2 },
      'Proxmox VE': { example: pve, count: 2, issues: 0 },
      Switching: { example: usw, count: 1, issues: 0 },
      Gateways: { example: udm, count: 1, issues: 0 },
      Guests: { example: vm, count: 1, issues: 0 },
      Other: { example: other, count: 1, issues: 0 },
    },
    sites: ['North', 'South'],
    missing: false,
    matches: 12,
    candidates: 26,
    items: [gw, sw, ap],
    directory: page([sw, gw, ap, mt, pve], { pages: 3, total: 12 }),
    current: sw,
    parent: gw,
    related: page([ap, mt], { pages: 2, total: 7 }),
    branches: page([
      { root: gw, related: page([sw, ap], { pages: 2, total: 7 }) },
      { root: pve, related: page<FleetDevice>([]) },
    ]),
    ...over,
  }
}
const alert = (id: string, more: Partial<AlertEvent>): AlertEvent => ({
  id,
  rule_id: null,
  device_id: 'sw',
  tenant_id: 'tenant',
  status: 'firing',
  severity: 'critical',
  metric: null,
  value: null,
  threshold: null,
  message: 'No response for 5 minutes',
  is_flapping: false,
  acknowledged_at: null,
  silenced_until: null,
  fired_at: '2026-01-01T08:05:00Z',
  resolved_at: null,
  ...more,
})
const a1 = alert('a1', { device_hostname: 'switch-1', rule_name: 'Link down' })
const a2 = alert('a2', {
  device_id: 'gw',
  severity: 'warning',
  metric: 'agent:reach',
  message: 'Agent silent',
  acknowledged_at: '2026-01-01T08:10:00Z',
  acknowledged_by_name: 'Sam',
  silenced_until: '2099-01-01T00:00:00Z',
})
const a3 = alert('a3', {
  device_id: 'ap',
  severity: 'info',
  metric: 'cpu_load',
  message: 'CPU high',
  silenced_until: '2000-01-01T00:00:00Z',
})
const r1 = alert('r1', {
  device_id: 'gw',
  device_hostname: 'gateway-1',
  status: 'resolved',
  metric: 'if:snmp:errors',
  message: 'Errors cleared',
  resolved_at: '2026-01-01T07:00:00Z',
})
const list = (items: AlertEvent[], total = items.length) => ({
  items,
  total,
  page: 1,
  per_page: 4,
})
// A fixed hour for pictures of the screen; the default is relative to now.
const then = Date.parse('2026-01-01T10:00:00Z')
const rate = (name: string, minute: number, rx: number | null, tx: number | null, at = Date.now()) =>
  ({
    bucket: new Date(at - minute * 60000).toISOString(),
    interface: name,
    avg_rx_bps: rx,
    avg_tx_bps: tx,
    max_rx_bps: rx,
    max_tx_bps: tx,
  }) as InterfaceMetricPoint

type Answer = (tenant: string | null | undefined, o: WorkspaceOptions) => FleetWorkspace
function setup({
  answer = () => index(),
  firing = list([a1, a2, a3], 3),
  resolved = list([r1]),
  wireless = { native: 2, sites: [{ wireless: 3 }] } as unknown,
  rates = [] as InterfaceMetricPoint[],
}: {
  answer?: Answer
  firing?: ReturnType<typeof list> | Error
  resolved?: ReturnType<typeof list> | Error
  wireless?: unknown
  rates?: InterfaceMetricPoint[] | Error
} = {}) {
  const give = <T,>(v: T | Error) => (v instanceof Error ? Promise.reject(v) : Promise.resolve(v))
  return {
    // Drawn in LastDay.test.tsx. One device or none draws nothing.
    day: vi.spyOn(metricsApi, 'fleetDay').mockResolvedValue({ start: '', step_minutes: 15, devices: [] }),
    workspace: vi
      .spyOn(metricsApi, 'workspace')
      .mockImplementation(async (tenant, o) => answer(tenant, o)),
    interfaces: vi.spyOn(metricsApi, 'interfaces').mockImplementation(() => give(rates)),
    alerts: vi
      .spyOn(alertsApi, 'getAlerts')
      .mockImplementation((_, p) => give(p?.status === 'resolved' ? resolved : firing)),
    get: vi
      .spyOn(api, 'get')
      .mockImplementation(() => give(wireless).then((data) => ({ data })) as never),
    acknowledge: vi.spyOn(alertsApi, 'acknowledgeAlert').mockResolvedValue(undefined as never),
    silence: vi.spyOn(alertsApi, 'silenceAlert').mockResolvedValue(undefined as never),
  }
}
const sent = (spy: { mock: { calls: unknown[][] } }) =>
  spy.mock.calls.map((c) => c[1] as WorkspaceOptions)

// Tags, classes, attributes and text, in document order.
function outline(node: Element, depth = 0): string {
  const pad = '  '.repeat(depth)
  let out = ''
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === 3) {
      if (child.textContent?.trim()) out += pad + JSON.stringify(child.textContent) + '\n'
      continue
    }
    if (!(child instanceof Element)) continue
    const attrs = child
      .getAttributeNames()
      .filter((n) => n !== 'class' && n !== 'value')
      .sort()
      .map((n) => n + '=' + JSON.stringify(child.getAttribute(n)))
      .join(' ')
    const cls = child.getAttribute('class')
    const value =
      child instanceof HTMLSelectElement || child instanceof HTMLInputElement
        ? ' value=' +
          JSON.stringify(child.value) +
          (child instanceof HTMLInputElement && child.checked ? ' checked' : '')
        : ''
    out +=
      pad +
      child.tagName.toLowerCase() +
      (cls ? '.' + cls.trim().split(/\s+/).join('.') : '') +
      (attrs ? ' ' + attrs : '') +
      value +
      '\n'
    if (child.tagName.toLowerCase() !== 'svg') out += outline(child, depth + 1)
  }
  return out
}
// The snapshot time is the moment the answer arrived; everything else is fixed.
function picture(container: Element) {
  const small = Array.from(container.querySelectorAll('small')).find((s) =>
    s.textContent?.startsWith('Snapshot '),
  )
  const text = outline(container)
  return small ? text.replace(small.textContent!.slice('Snapshot '.length), '[now]') : text
}
async function tabStops(u: ReturnType<typeof userEvent.setup>) {
  const seen: string[] = []
  for (let i = 0; i < 120; i++) {
    await u.tab()
    const el = document.activeElement
    if (!el || el === document.body) break
    const name =
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      (el.textContent ?? '').replace(/\s+/g, ' ').trim() ||
      (el.closest('label')?.textContent ?? '').replace(/\s+/g, ' ').trim()
    const line = el.tagName.toLowerCase() + ' ' + name
    if (seen.length && line === seen[0] && el === first) break
    if (!seen.length) first = el
    seen.push(line)
  }
  return seen
}
let first: Element | null = null

beforeEach(() => {
  who.user = { id: 'u1', tenant_id: 'tenant' } as User
  who.admin = false
  who.write = true
  navigate.mockClear()
  first = null
  saved.clear()
  useUIStore.setState({ freshness: 10, selectedTenantId: null })
})
afterEach(() => vi.restoreAllMocks())

describe('who sees what', () => {
  it('renders nothing and asks nothing for a user without an organization', () => {
    who.user = { id: 'u1', tenant_id: null }
    const m = setup()
    const { container } = render(<FleetHome mode="overview" />)
    expect(container.innerHTML).toBe('')
    expect(m.workspace).not.toHaveBeenCalled()
    expect(m.alerts).not.toHaveBeenCalled()
  })
  it('renders nothing when signed out', () => {
    who.user = null
    const m = setup()
    const { container } = render(<FleetHome mode="devices" />)
    expect(container.innerHTML).toBe('')
    expect(m.workspace).not.toHaveBeenCalled()
  })
  it('gives a super admin with no organization selected the fleet without alert requests', async () => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    const m = setup({ rates: [rate('ether1', 1, 5000, 7000, then)] })
    const { container } = render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('heading', { level: 1, name: '9 of 12 devices are online' })).toBeVisible()
    // The device in view says whose it is.
    expect(within(container.querySelector<HTMLElement>('.ws-device')!).getByText('Example Org')).toBeVisible()
    await screen.findByTestId('chart')
    expect(screen.getByText('Choose an organization to see its alerts')).toBeVisible()
    expect(m.workspace.mock.calls[0][0]).toBeNull()
    expect(sent(m.workspace)).toEqual([{ mode: 'overview', freshness: 10, incident: undefined }])
    expect(m.alerts).not.toHaveBeenCalled()
    expect(m.get).not.toHaveBeenCalled()
    expect(m.day).not.toHaveBeenCalled()
    expect(screen.queryByText('Recently resolved')).toBeNull()
    expect(screen.queryByTestId('events')).toBeNull()
    expect(screen.queryByRole('link', { name: /wireless (clients|count)/i })).toBeNull()
    expect(
      Array.from(screen.getByLabelText('Chart device').querySelectorAll('option')).map(
        (o) => o.textContent,
      ),
    ).toEqual(['Example Org / gateway-1', 'Example Org / switch-1', 'Example Org / ap-1'])
    expect(container.querySelector('.ws-node small')?.textContent).toBe('Example Org · North')
    expect(container.querySelector('.ws-node.child small')?.textContent).toBe('Example Org · ')
    expect(picture(container)).toMatchSnapshot()
  })
  it('uses the organization a super admin selected', async () => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    useUIStore.setState({ selectedTenantId: 'org-2' })
    const m = setup()
    const { container } = render(<FleetHome mode="overview" />)
    await screen.findByRole('heading', { level: 1, name: '9 of 12 devices are online' })
    // The bar names the one organization in view, so the page does not repeat it.
    expect(within(container.querySelector<HTMLElement>('.ws-device')!).queryByText('Example Org')).toBeNull()
    expect(m.workspace.mock.calls[0][0]).toBe('org-2')
    await waitFor(() => expect(m.alerts).toHaveBeenCalledTimes(2))
    expect(m.alerts.mock.calls.map((c) => c[0])).toEqual(['org-2', 'org-2'])
    expect(m.get).toHaveBeenCalledWith('/api/tenants/org-2/fleet/wireless-counts')
    expect(screen.getByTestId('events')).toHaveAttribute('data-tenant', 'org-2')
    expect(screen.getByTestId('events')).toHaveAttribute('data-super', 'false')
  })
  it('keeps an organization user in their own organization whatever is stored', async () => {
    useUIStore.setState({ selectedTenantId: 'org-2' })
    const m = setup()
    render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    expect(m.workspace.mock.calls[0][0]).toBe('tenant')
  })
  it('hides alert actions and selection from a read-only user', async () => {
    who.write = false
    setup()
    const { unmount } = render(<FleetHome mode="overview" />)
    await screen.findByText('switch-1 · Link down')
    expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Silence 1 hour' })).toBeNull()
    expect(screen.getByText('Acknowledged Sam · [2026-01-01T08:10:00Z]')).toBeInTheDocument()
    unmount()
    render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    expect(screen.queryByRole('checkbox', { name: /^Select / })).toBeNull()
    expect(screen.getByRole('link', { name: 'Table' })).toBeVisible()
  })
})

describe('loading, failure and empty states', () => {
  it.each([
    ['overview', 'the overview'],
    ['devices', 'devices'],
    ['network', 'the topology view'],
  ] as const)('says what is loading and what failed for %s', async (mode, subject) => {
    const m = setup({ firing: list([], 0) })
    let fail!: (e: Error) => void
    m.workspace.mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)))
    const { container } = render(<FleetHome mode={mode} />)
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('Loading ' + subject + '…')
    expect(container.children).toHaveLength(1)
    expect(status.tagName).toBe('P')
    fail(new Error('down'))
    const failed = await screen.findByRole('alert')
    expect(failed).toHaveTextContent(/^Couldn’t load .*\.Retry$/)
    expect(failed).toHaveTextContent('Couldn’t load ' + subject + '.')
    expect(failed.className).toBe('flex flex-wrap items-center gap-3')
    const retry = within(failed).getByRole('button', { name: 'Retry' })
    expect(retry.className).toBe(
      'rounded-md border px-3 py-1.5 text-sm hover:bg-panel disabled:opacity-60',
    )
    expect(retry).toBeEnabled()
    await userEvent.click(retry)
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
    expect(m.workspace).toHaveBeenCalledTimes(2)
    expect(container.querySelector('.ws')).toHaveAttribute('aria-busy', 'false')
  })
  it('returns to the loading line while a first load is retried', async () => {
    const m = setup()
    m.workspace.mockRejectedValueOnce(new Error('down'))
    m.workspace.mockImplementationOnce(() => new Promise(() => {}))
    render(<FleetHome mode="devices" />)
    await userEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Loading devices…')
    expect(screen.queryByRole('alert')).toBeNull()
  })
  it('replaces a loaded view with the failure when a refresh fails, and disables the button while retrying', async () => {
    const m = setup()
    const { queryClient } = render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    m.workspace.mockRejectedValueOnce(new Error('down'))
    m.workspace.mockImplementationOnce(() => new Promise(() => {}))
    void queryClient.refetchQueries({ queryKey: ['workspace'] })
    expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t load devices.')
    expect(screen.queryByText('12 of 12 devices')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('button', { name: 'Retrying…' })).toBeDisabled()
  })
  it.each(['overview', 'devices', 'network'] as const)(
    'offers to add a device when the organization has none (%s)',
    async (mode) => {
      const m = setup({ answer: () => index({ total: 0 }) })
      render(<FleetHome mode={mode} />)
      expect(await screen.findByRole('heading', { level: 1, name: 'No devices yet' })).toBeVisible()
      const add = screen.getByRole('link', { name: 'Add a device' })
      expect(add).toHaveAttribute('href', '/tenants/$tenantId/devices')
      expect(m.get).not.toHaveBeenCalled()
      expect(m.interfaces).not.toHaveBeenCalled()
      expect(m.alerts.mock.calls.map((c) => c[1])).toEqual(
        mode === 'overview' ? [{ status: 'firing', per_page: 4, order: 'severity' }] : [],
      )
    },
  )
  it('asks a super admin with no devices in view to select an organization', async () => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    setup({ answer: () => index({ total: 0 }) })
    const { container } = render(<FleetHome mode="overview" />)
    await screen.findByText('No devices yet')
    expect(outline(container)).toBe(
      'div.ws aria-busy="false"\n' +
        '  h1\n' +
        '    "No devices yet"\n' +
        '  p\n' +
        '    "Select an organization in the header."\n',
    )
  })
})

describe('overview', () => {
  it('links grouped problems to their evidence, with alert controls still available', async () => {
    const opened_at = new Date(Date.now() - 100 * 60_000).toISOString()
    const attention = {
      total: 4,
      items: [{
        id: 'overload', severity: 'warning' as const, title: 'switch-1: processor load is high',
        opened_at, devices: 1, sites: ['West'], firing: 2, traffic_device: 'sw', clue: 'Processor load reached 96%.',
      }],
      backup: { id: 'gw', hostname: 'Gateway', failed_at: opened_at },
    }
    setup({ answer: () => index({ attention }) })
    const user = userEvent.setup()
    render(<FleetHome mode="overview" />)
    const link = await screen.findByRole('link', { name: /processor load is high/ })
    expect(link).toHaveAttribute('href', '/tenants/$tenantId/incidents/$incidentId')
    expect(JSON.parse(link.dataset.params!)).toEqual({ tenantId: 'tenant', incidentId: 'overload' })
    expect(link).toHaveTextContent('1 device at West')
    expect(link).toHaveTextContent('2 active alerts')
    expect(link).toHaveTextContent('1 h 40 min')
    expect(link).toHaveTextContent('Processor load reached 96%.')
    const traffic = screen.getByRole('link', { name: /View traffic/ })
    expect(JSON.parse(traffic.dataset.search!)).toEqual({ view: 'traffic' })
    expect(JSON.parse(traffic.dataset.params!)).toEqual({ tenantId: 'tenant', deviceId: 'sw' })
    const backup = screen.getByRole('link', { name: /Gateway.*backup failed/i })
    expect(JSON.parse(backup.dataset.search!)).toEqual({ view: 'configure', section: 'config' })
    expect(screen.getByRole('link', { name: /All 4 open incidents/ })).toHaveAttribute('href', '/incidents')
    await user.click(screen.getByText('Individual alerts'))
    const alerts = screen.getByRole('region', { name: 'Device alerts' })
    expect(within(alerts.querySelector<HTMLElement>('.ws-incident')!).getByRole('button', { name: 'Acknowledge' })).toBeVisible()
  })

  it('renders an incident on the selected device, with every request it makes', async () => {
    const m = setup({
      rates: [
        rate('ether1', 3, 1000, 2000, then),
        rate('ether1', 2, 9000, null, then),
        rate('ether1', 1, 4000, 8000, then),
        rate('ether2', 1, 10, 10, then),
        rate('wan', 1, 2000, 2000, then),
      ],
    })
    const { container } = render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('heading', { level: 2, name: 'switch-1 · Link down' })).toBeVisible()
    await screen.findByTestId('chart')
    await screen.findByText('5 wireless clients')
    await screen.findByText('Recently resolved')
    await screen.findByText(/Errors cleared/)

    expect(m.workspace.mock.calls.every((c) => c[0] === 'tenant')).toBe(true)
    expect(sent(m.workspace)).toEqual([
      { mode: 'overview', freshness: 10, incident: undefined },
      { mode: 'overview', freshness: 10, incident: 'sw' },
    ])
    expect(m.alerts.mock.calls).toEqual([
      ['tenant', { status: 'firing', per_page: 4, order: 'severity' }],
      ['tenant', { status: 'resolved', per_page: 3 }],
    ])
    expect(m.get.mock.calls).toEqual([['/api/tenants/tenant/fleet/wireless-counts']])
    expect(m.day.mock.calls).toEqual([['tenant']])
    expect(m.interfaces).toHaveBeenCalledTimes(1)
    const [tenant, id, start, end] = m.interfaces.mock.calls[0]
    expect([tenant, id]).toEqual(['tenant', 'gw'])
    expect(Date.parse(end) - Date.parse(start)).toBe(3600000)
    expect(m.acknowledge).not.toHaveBeenCalled()
    expect(m.silence).not.toHaveBeenCalled()

    expect(screen.getByRole('heading', { level: 1, name: '9 of 12 devices are online' })).toBeVisible()
    expect(screen.getByRole('link', { name: '3 active alerts' })).toHaveAttribute('href', '/alerts')
    expect(screen.getByText('1 in maintenance')).toBeVisible()
    const review = screen.getByRole('link', { name: '2 devices need review (1 stale)' })
    expect(review).toHaveAttribute('data-search', '{"issues":true}')
    expect(screen.getByText('5 of 7 downstream devices reporting online')).toBeVisible()
    const needs = within(screen.getByRole('region', { name: 'Needs attention' }))
    expect(needs.getByText('critical')).toBeVisible()
    // How long ago, with the exact time on it.
    expect(within(container.querySelector<HTMLElement>('.ws-incident')!).getByText('(2026-01-01T08:05:00Z ago)'))
      .toHaveAttribute('title', '[2026-01-01T08:05:00Z]')
    expect(needs.getAllByRole('group')).toHaveLength(2) // the other two alerts
    expect(screen.getByRole('link', { name: 'All active alerts (3)' })).toBeVisible()
    expect(screen.getByText('Silenced until [2099-01-01T00:00:00Z]')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Upstream traffic/ })).toHaveAttribute(
      'data-search',
      '{"device":"gw"}',
    )
    expect(screen.getByLabelText('Find chart device')).toHaveValue('')
    expect(screen.getByLabelText('Chart device')).toHaveValue('gw')
    expect(
      Array.from(screen.getByLabelText('Interface').querySelectorAll('option')).map((o) => o.textContent),
    ).toEqual(['ether1', 'wan'])
    expect(screen.getByLabelText('Interface')).toHaveValue('ether1')
    expect(screen.getByTestId('chart')).toHaveAttribute('data-interface', 'ether1')
    expect(screen.getByTestId('chart')).toHaveAttribute('data-points', '3')
    expect(screen.getByTestId('chart')).toHaveAttribute('data-hour', 'number')
    expect(screen.getByText(formatBps(4000))).toBeVisible()
    expect(screen.getByText(formatBps(8000))).toBeVisible()
    expect(
      screen.getByText(
        (_, el) =>
          el?.tagName === 'SMALL' &&
          (el.textContent ?? '').startsWith(
            'Last hour · Peak averages RX ' + formatBps(9000) + ' · TX ' + formatBps(8000) + 'Latest interval [',
          ),
      ),
    ).toBeVisible()
    expect(screen.getByText('Last known rates · no recent samples')).toBeVisible()
    expect(screen.queryByText('Minimum peak')).toBeNull()
    expect(screen.getByTestId('events')).toHaveAttribute('data-tenant', 'tenant')
    expect(container.querySelector('#branch-inspector')?.className).toBe('ws-inspector')
    expect(picture(container)).toMatchSnapshot()
  })

  it('moves through the overview by keyboard in a fixed order', async () => {
    setup({ rates: [rate('ether1', 1, 4000, 8000)] })
    render(<FleetHome mode="overview" />)
    await screen.findByText('switch-1 · Link down')
    await screen.findByTestId('chart')
    await screen.findByText('5 wireless clients')
    await screen.findByText(/Errors cleared/)
    expect(await tabStops(userEvent.setup())).toMatchSnapshot()
  })

  it.each([
    ['an offline device', { current: sw }, 'switch-1 · offline', 9],
    ['a stale device', { current: ap }, 'ap-1 · Last contact overdue', 9],
    ['a healthy device', { current: gw, parent: null }, null, 9],
    ['a device in maintenance', { current: mt }, null, 9],
    ['no device', { current: null, parent: null }, null, 9],
    ['no online count', { current: gw, online: undefined }, null, 10],
  ] as const)('heads the page for %s with no alert on it', async (_, over, headline, online) => {
    setup({ answer: () => index(over as Partial<FleetWorkspace>), firing: list([], 0) })
    const { container } = render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('heading', { level: 1, name: online + ' of 12 devices are online' })).toBeVisible()
    expect(await screen.findByRole('link', { name: 'No active alerts' })).toBeVisible()
    // Nothing is headed as needing attention unless something does.
    const needs = screen.queryByRole('region', { name: 'Needs attention' })
    if (headline) expect(within(needs!).getByRole('heading', { level: 2 })).toHaveTextContent(headline)
    else expect(needs).toBeNull()
    expect(container.querySelectorAll('.ws-event')).toHaveLength(1) // recently resolved only
  })

  it.each([
    [{ online: 12, issues: 0, stale: 0 }, 'All 12 devices are online'],
    [{ online: 1, total: 1, issues: 0, stale: 0 }, 'Your device is online'],
    [{ online: 0 }, '0 of 12 devices are online'],
  ])('says it in one sentence', async (over, sentence) => {
    setup({ answer: () => index({ current: gw, parent: null, ...over }), firing: list([], 0) })
    render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('heading', { level: 1, name: sentence })).toBeVisible()
  })

  it.each([
    ['an online router', gw, true, true],
    ['an offline device', sw, true, false],
    ['a hypervisor', pve, true, false],
    ['a viewer', gw, false, false],
  ] as const)('offers to connect to %s only where that can work', async (_, current, write, offered) => {
    who.write = write
    setup({ answer: () => index({ current, parent: null }), firing: list([], 0) })
    render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('link', { name: 'Open device' })).toHaveAttribute(
      'data-params', JSON.stringify({ tenantId: 'tenant', deviceId: current.id }))
    expect(!!screen.queryByRole('group', { name: 'Connect' })).toBe(offered)
  })

  it('counts alerts, review and wireless in words', async () => {
    const m = setup({
      answer: () => index({ issues: 1, stale: 0, maintenance: 0, current: gw, parent: null }),
      firing: list([a2], 1),
      wireless: { native: null, sites: [{ wireless: 4 }, { wireless: 2 }] },
    })
    const { container } = render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('link', { name: '1 active alert' })).toBeVisible()
    expect(screen.getByRole('link', { name: '1 device needs review' })).toBeVisible()
    expect(await screen.findByRole('link', { name: '6 wireless clients' })).toHaveAttribute('href', '/wireless')
    expect(screen.queryByText(/in maintenance$/, { selector: '.ws-summary span' })).toBeNull()
    // An acknowledged alert is listed and is not the headline.
    expect(screen.getByRole('heading', { level: 1, name: '9 of 12 devices are online' })).toBeVisible()
    expect(within(screen.getByRole('region', { name: 'Needs attention' })).getByText(/Remote poller/)).toBeVisible()
    expect(container.querySelector('.ws-incident')).toBeNull()
    expect(sent(m.workspace).at(-1)).toEqual({ mode: 'overview', freshness: 10, incident: 'gw' })
  })

  it('names an alert from its device, rule or metric', async () => {
    setup({
      answer: () => index({ current: ap, parent: null }),
      firing: list([a3, alert('a4', { device_id: 'ap', metric: null })], 2),
    })
    render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('heading', { level: 2, name: 'ap-1 · cpu load' })).toBeVisible()
    expect(within(document.querySelector<HTMLElement>('.ws-incident')!).getByText('info')).toBeVisible()
    expect(screen.getByText('Device · Alert')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Silence 1 hour' })).toHaveLength(2)
  })

  it('keeps unknown alert and wireless states distinct from zero', async () => {
    const m = setup({ wireless: { native: null, sites: [] } })
    m.alerts.mockImplementation(() => new Promise(() => {}))
    render(<FleetHome mode="overview" />)
    expect(await screen.findByText('Checking alerts…')).toBeVisible()
    expect(await screen.findByRole('link', { name: 'Wireless count unavailable' })).toBeVisible()
    expect(screen.getByText('Loading history…')).toBeVisible()
    expect(screen.queryByText(/active alert/)).toBeNull()
  })

  it('offers a retry when alerts fail, and says history is unavailable', async () => {
    const m = setup({ firing: new Error('down'), resolved: new Error('down'), wireless: new Error('down') })
    render(<FleetHome mode="overview" />)
    const failed = await screen.findByText(/Alert status unavailable\./)
    expect(failed).toHaveAttribute('role', 'alert')
    expect(await screen.findByText('Alert history unavailable')).toBeVisible()
    expect(await screen.findByRole('link', { name: 'Wireless count unavailable' })).toBeVisible()
    const before = m.alerts.mock.calls.filter((c) => c[1]?.status === 'firing').length
    await userEvent.click(within(failed).getByRole('button', { name: 'Retry' }))
    await waitFor(() =>
      expect(m.alerts.mock.calls.filter((c) => c[1]?.status === 'firing')).toHaveLength(before + 1),
    )
  })

  it('says when nothing was resolved, the device is missing or nothing can be charted', async () => {
    setup({
      answer: () => index({ missing: true, current: null, parent: null, items: [], candidates: 0 }),
      firing: list([], 0),
      resolved: list([]),
    })
    const { container } = render(<FleetHome mode="overview" />)
    expect(await screen.findByText('No resolved alerts')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('Device unavailable in this organization.')
    expect(screen.getByText('No chart device available.')).toBeVisible()
    expect(screen.queryByLabelText('Chart device')).toBeNull()
    expect(container.querySelector('.ws-branch')?.children).toHaveLength(1)
    expect(screen.getByText('Contact stale after')).toBeVisible()
  })

  it('shows hypervisor history for a selected hypervisor until a chart device is chosen', async () => {
    const m = setup({
      answer: () =>
        index({ current: pve, parent: null, related: page<FleetDevice>([]), candidates: 2, items: [gw, sw] }),
      firing: list([], 0),
    })
    const { unmount } = render(<FleetHome mode="overview" />)
    expect(await screen.findByTestId('proxmox')).toHaveAttribute(
      'data-url',
      '/api/tenants/tenant/integrations/proxmox/device/pve',
    )
    expect(screen.getByText('No recorded downstream links')).toBeVisible()
    expect(screen.getByText('192.0.2.5')).toBeVisible()
    expect(screen.getByText('Never')).toBeVisible()
    expect(m.interfaces).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Chart device')).toBeNull()
    unmount()
    render(<FleetHome mode="overview" focus="gw" />)
    expect(await screen.findByRole('link', { name: /Selected device traffic/ })).toBeVisible()
    expect(screen.queryByTestId('proxmox')).toBeNull()
    expect(screen.queryByLabelText('Find chart device')).toBeNull()
    expect(m.interfaces).toHaveBeenCalledTimes(1)
  })

  it.each([
    [{ candidates: 1, items: [sw] }, 'switch-1'],
    [{ candidates: 2, items: [sw, gw] }, 'Device traffic'],
    [{ candidates: 2, items: [ap, gw] }, 'Selected device traffic'],
  ] as const)('labels the chart by what it charts', async (over, name) => {
    setup({ answer: () => index(over as unknown as Partial<FleetWorkspace>), firing: list([], 0) })
    render(<FleetHome mode="overview" />)
    expect(await screen.findByRole('link', { name: new RegExp('^' + name) })).toHaveAttribute(
      'data-search',
      JSON.stringify({ device: over.items[0].id }),
    )
    expect(!!screen.queryByLabelText('Chart device')).toBe(over.candidates > 1)
  })

  it('acknowledges and silences through the alert routes and reloads alert state', async () => {
    const m = setup()
    render(<FleetHome mode="overview" />)
    await screen.findByText('switch-1 · Link down')
    const incident = document.querySelector('.ws-incident') as HTMLElement
    const calls = () => m.alerts.mock.calls.filter((c) => c[1]?.status === 'firing').length
    let before = calls()
    await userEvent.click(within(incident).getByRole('button', { name: 'Acknowledge' }))
    await waitFor(() => expect(m.acknowledge.mock.calls).toEqual([['tenant', 'a1']]))
    await waitFor(() => expect(calls()).toBe(before + 1))
    before = calls()
    await userEvent.click(within(incident).getByRole('button', { name: 'Silence 1 hour' }))
    await waitFor(() => expect(m.silence.mock.calls).toEqual([['tenant', 'a1', 60]]))
    await waitFor(() => expect(calls()).toBe(before + 1))
    expect(screen.queryByText('Could not update alert. Try again.')).toBeNull()
  })

  it('reports a failed alert action beside the buttons', async () => {
    const m = setup()
    m.acknowledge.mockRejectedValue(new Error('down'))
    render(<FleetHome mode="overview" />)
    await screen.findByText('switch-1 · Link down')
    const incident = document.querySelector('.ws-incident') as HTMLElement
    await userEvent.click(within(incident).getByRole('button', { name: 'Acknowledge' }))
    const failed = await within(incident).findByRole('alert')
    expect(failed).toHaveTextContent('Could not update alert. Try again.')
    expect(failed.parentElement?.className).toBe('ws-links')
  })

  it('asks again when the chart device or the downstream page changes', async () => {
    const m = setup()
    const u = userEvent.setup()
    render(<FleetHome mode="overview" />)
    await screen.findByText('switch-1 · Link down')
    await waitFor(() => expect(sent(m.workspace)).toHaveLength(2))
    await u.selectOptions(screen.getByLabelText('Chart device'), 'ap')
    await waitFor(() =>
      expect(sent(m.workspace).at(-1)).toEqual({ mode: 'overview', freshness: 10, incident: 'sw', focus: 'ap' }),
    )
    await u.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() =>
      expect(sent(m.workspace).at(-1)).toEqual({
        mode: 'overview',
        freshness: 10,
        incident: 'sw',
        focus: 'ap',
        children: { gw: 1 },
      }),
    )
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled()
    expect(screen.getByText('1 / 2')).toBeVisible()
    await u.type(screen.getByLabelText('Find chart device'), 'ap')
    await waitFor(() => expect(sent(m.workspace).at(-1)).toMatchObject({ term: 'ap', focus: 'ap' }))
    expect(sent(m.workspace).some((o) => o.term === 'a')).toBe(false)
  })

  it('keeps a requested incident and scrolls a narrow screen to it', async () => {
    const m = setup()
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as never
    render(<FleetHome mode="overview" incident="sw" />)
    await screen.findByText('switch-1 · Link down')
    expect(sent(m.workspace).every((o) => o.incident === 'sw')).toBe(true)
    expect(window.matchMedia).toHaveBeenCalledWith('(max-width: 830px)')
    expect(scroll).toHaveBeenCalledWith({ block: 'start' })
    expect(scroll.mock.contexts[0]).toBe(document.getElementById('branch-inspector'))
  })
})

describe('the contact stale setting', () => {
  it('is read from the stored state for the first request', async () => {
    useUIStore.setState({ freshness: 60 })
    const m = setup()
    render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    expect(sent(m.workspace)).toEqual([{ mode: 'devices', freshness: 60 }])
    expect(screen.getByLabelText(/Contact stale after/)).toHaveValue('60')
  })
  it.each(['overview', 'devices', 'network'] as const)(
    'is offered in %s, stored when changed, and sent with the next request',
    async (mode) => {
      const m = setup({ firing: list([], 0) })
      render(<FleetHome mode={mode} />)
      const select = await screen.findByLabelText(/Contact stale after/)
      expect(select.closest('label')?.className).toBe('text-sm text-text-secondary')
      expect(select.closest('label')?.textContent).toBe(
        'Contact stale after 2 min5 min10 min15 min30 min60 min360 min1440 min',
      )
      expect(select).toHaveValue('10')
      expect(select.className).toContain('p-1 bg-panel')
      expect(screen.getAllByLabelText(/Contact stale after/)).toHaveLength(1)
      await userEvent.selectOptions(select, '30')
      expect(useUIStore.getState().freshness).toBe(30)
      expect(JSON.parse(saved.get('tod-ui-state')!).state.freshness).toBe(30)
      await waitFor(() => expect(sent(m.workspace).at(-1)).toMatchObject({ mode, freshness: 30 }))
      expect(screen.getByLabelText(/Contact stale after/)).toHaveValue('30')
    },
  )
  it('decides when the charted rates are called last known', async () => {
    setup({ rates: [rate('ether1', 5, 4000, 8000)], firing: list([], 0) })
    render(<FleetHome mode="overview" />)
    await screen.findByTestId('chart')
    expect(screen.queryByText('Last known rates · no recent samples')).toBeNull()
    await userEvent.selectOptions(screen.getByLabelText(/Contact stale after/), '2')
    const note = await screen.findByText('Last known rates · no recent samples')
    expect(note).toHaveAttribute('role', 'status')
    expect(screen.getByTestId('chart')).toBeVisible()
  })
})

describe('when the route owns the options', () => {
  it('sends the route options unchanged, reports the device in view, and passes changes up', async () => {
    const m = setup()
    const onOptions = vi.fn()
    const u = userEvent.setup()
    render(<FleetHome mode="overview" term="x" onOptions={onOptions} />)
    await screen.findByText('switch-1 · Link down')
    expect(sent(m.workspace)).toEqual([{ mode: 'overview', term: 'x', freshness: 10 }])
    expect('incident' in sent(m.workspace)[0]).toBe(false)
    await waitFor(() =>
      expect(onOptions).toHaveBeenCalledWith({ mode: 'overview', term: 'x', freshness: 10, focus: 'sw' }, true),
    )
    onOptions.mockClear()
    await u.selectOptions(screen.getByLabelText('Chart device'), 'ap')
    expect(onOptions).toHaveBeenCalledWith({ mode: 'overview', term: 'x', freshness: 10, focus: 'ap' }, false)
    onOptions.mockClear()
    await u.type(screen.getByLabelText('Find chart device'), 'y')
    await waitFor(() =>
      expect(onOptions).toHaveBeenCalledWith({ mode: 'overview', term: 'xy', freshness: 10 }, true),
    )
    expect(sent(m.workspace)).toHaveLength(1)
  })
  it('does not report a device when the one asked for is missing', async () => {
    setup({ answer: () => index({ missing: true }) })
    const onOptions = vi.fn()
    render(<FleetHome mode="devices" focus="gone" onOptions={onOptions} />)
    await screen.findByText('Device unavailable in this organization.')
    await new Promise((r) => setTimeout(r, 50))
    expect(onOptions).not.toHaveBeenCalled()
    expect(screen.queryByText('No matching devices')).toBeNull()
    expect(screen.queryByLabelText('Device workspace')).toBeNull()
  })
  it('resets page, focus and expanded branches when a filter changes', async () => {
    setup()
    const onOptions = vi.fn()
    const u = userEvent.setup()
    render(<FleetHome mode="devices" focus="sw" page={2} status="offline" onOptions={onOptions} />)
    await screen.findByText('12 of 12 devices')
    const base = { mode: 'devices', status: 'offline', freshness: 10, page: 0, focus: undefined, children: {} }
    await u.selectOptions(screen.getByLabelText('Platform'), 'SNMP')
    expect(onOptions).toHaveBeenLastCalledWith({ ...base, group: 'SNMP' }, false)
    await u.selectOptions(screen.getByLabelText('Site'), 'South')
    expect(onOptions).toHaveBeenLastCalledWith({ ...base, site: 'South' }, false)
    await u.selectOptions(screen.getByLabelText('Status'), '')
    expect(onOptions).toHaveBeenLastCalledWith({ ...base, status: undefined }, false)
    await u.click(screen.getByLabelText('Needs review'))
    expect(onOptions).toHaveBeenLastCalledWith({ ...base, issues: true }, false)
    await u.click(screen.getAllByRole('button', { name: 'Next page' })[0])
    expect(onOptions).toHaveBeenLastCalledWith(
      { mode: 'devices', status: 'offline', freshness: 10, page: 1, focus: undefined, children: {} },
      false,
    )
    await u.click(screen.getByRole('button', { name: /gateway-1/ }))
    expect(onOptions).toHaveBeenLastCalledWith(
      { mode: 'devices', status: 'offline', freshness: 10, page: undefined, focus: 'gw', children: {} },
      false,
    )
  })
})

describe('devices', () => {
  const answer: Answer = (_, o) => {
    const current = [sw, gw, ap, mt, pve].find((d) => d.id === o.focus) ?? sw
    return index({ current, parent: current === gw ? null : gw })
  }
  it('renders the list, the selected record and its relationships', async () => {
    const m = setup({
      answer,
      rates: [rate('ether1', 1, 4000, 8000, then), rate('ether2', 1, 10, 10, then)],
    })
    const { container } = render(<FleetHome mode="devices" group="SNMP" site="North" issues status="offline" term="sw" />)
    expect(await screen.findByRole('heading', { level: 1, name: 'switch-1' })).toBeVisible()
    await screen.findByTestId('chart')
    expect(sent(m.workspace)).toEqual([
      { mode: 'devices', group: 'SNMP', site: 'North', issues: true, status: 'offline', term: 'sw', freshness: 10 },
    ])
    expect(m.alerts).not.toHaveBeenCalled()
    expect(m.get).not.toHaveBeenCalled()
    expect(m.interfaces.mock.calls.map((c) => [c[0], c[1]])).toEqual([['tenant', 'sw']])
    expect(screen.getByText('Example Org · North · SNMP · 192.0.2.2')).toBeVisible()
    expect(screen.getByText('Last contact [2026-01-01T08:00:00Z] · Last known readings')).toBeVisible()
    expect(screen.getByText('1h 6m')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Interface traffic' })).toBeVisible()
    expect(screen.getByText('Last known rates · no recent samples')).toBeVisible()
    expect(screen.getByText('Minimum peak')).toBeVisible()
    expect(screen.getByText('7 downstream')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Table' })).toHaveAttribute(
      'data-search',
      '{"search":"sw","platform":"SNMP","site":"North","issues":true,"status":"offline"}',
    )
    expect(screen.getByRole('link', { name: /Device details/ })).toHaveAttribute(
      'data-params',
      '{"tenantId":"tenant","deviceId":"sw"}',
    )
    expect(screen.getByLabelText('Find a device')).toHaveValue('sw')
    expect(screen.getByLabelText('Platform')).toHaveValue('SNMP')
    expect(screen.getByLabelText('Status')).toHaveValue('offline')
    expect(screen.getByLabelText('Site')).toHaveValue('North')
    expect(screen.getByLabelText('Needs review')).toBeChecked()
    expect(picture(container)).toMatchSnapshot()
  })
  it('formats readings, long uptimes and a root device with no links', async () => {
    setup({ answer: () => index({ current: gw, parent: null, related: page<FleetDevice>([]), sites: [] }) })
    render(<FleetHome mode="devices" />)
    expect(await screen.findByRole('heading', { level: 1, name: 'gateway-1' })).toBeVisible()
    expect(screen.getByText('7%')).toBeVisible()
    expect(screen.getByText('41%')).toBeVisible()
    expect(screen.getByText('2d 7h')).toBeVisible()
    expect(screen.getByText('Last contact [2026-01-01T09:00:00Z]')).toBeVisible()
    expect(screen.getByText('No recorded dependencies.')).toBeVisible()
    expect(await screen.findByText('No interface samples in the last hour.')).toBeVisible()
    expect(screen.queryByText('Minimum peak')).toBeNull()
    expect(screen.queryByLabelText('Site')).toBeNull()
    expect(screen.queryByLabelText('Interface')).toBeNull()
  })
  it('explains an empty or failed chart', async () => {
    const m = setup({ answer, rates: [rate('ether2', 1, 10, 10)] })
    const { unmount } = render(<FleetHome mode="devices" />)
    expect(await screen.findByText('No interfaces above the selected threshold.')).toBeVisible()
    expect(screen.getByText('Minimum peak')).toBeVisible()
    unmount()
    m.interfaces.mockRejectedValue(new Error('down'))
    const again = render(<FleetHome mode="devices" />)
    expect(await screen.findByText('Traffic unavailable')).toHaveAttribute('role', 'alert')
    again.unmount()
    m.interfaces.mockImplementation(() => new Promise(() => {}))
    render(<FleetHome mode="devices" />)
    expect(await screen.findByText('Loading rates…')).toBeVisible()
  })
  it('shows hypervisor history instead of traffic for a hypervisor', async () => {
    const m = setup({ answer })
    render(<FleetHome mode="devices" focus="pve" />)
    expect(await screen.findByTestId('proxmox')).toHaveAttribute(
      'data-url',
      '/api/tenants/tenant/integrations/proxmox/device/pve',
    )
    expect(screen.getByText('Last contact Never')).toBeVisible()
    expect(m.interfaces).not.toHaveBeenCalled()
  })
  it('counts the selection in the table link and keeps it per organization', async () => {
    setup({ answer })
    const u = userEvent.setup()
    render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    await u.click(screen.getByRole('checkbox', { name: 'Select gateway-1' }))
    await u.click(screen.getByRole('checkbox', { name: 'Select ap-1' }))
    expect(screen.getByRole('link', { name: 'Table · 2 selected' })).toBeVisible()
    expect(screen.getByRole('checkbox', { name: 'Select gateway-1' })).toBeChecked()
    await u.click(screen.getByRole('checkbox', { name: 'Select ap-1' }))
    expect(screen.getByRole('link', { name: 'Table · 1 selected' })).toBeVisible()
  })
  it('lists every organization for a super admin without table or selection', async () => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    setup({ answer })
    const { container } = render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    expect(screen.queryByRole('navigation', { name: 'Device view' })).toBeNull()
    expect(screen.queryByRole('checkbox', { name: /^Select / })).toBeNull()
    expect(container.querySelectorAll('.ws-list small.block')).toHaveLength(5)
    expect(container.querySelector('.ws-list small.block')).toHaveTextContent('Example Org')
  })
  it('says when nothing matches', async () => {
    setup({ answer: () => index({ current: null, parent: null, matches: 0, directory: page<FleetDevice>([]) }) })
    render(<FleetHome mode="devices" />)
    expect(await screen.findByText('No matching devices')).toBeVisible()
    expect(screen.getByText('0 of 12 devices')).toHaveAttribute('aria-live', 'polite')
    expect(screen.queryByRole('button', { name: 'Next page' })).toBeNull()
  })
  it('moves through the list by keyboard in a fixed order', async () => {
    setup({ answer, rates: [rate('ether1', 1, 4000, 8000)] })
    render(<FleetHome mode="devices" />)
    await screen.findByText('12 of 12 devices')
    await screen.findByTestId('chart')
    expect(await tabStops(userEvent.setup())).toMatchSnapshot()
  })
  it('debounces the search and sends one request for the finished term', async () => {
    const m = setup({ answer })
    render(<FleetHome mode="devices" page={2} focus="gw" />)
    await screen.findByText('12 of 12 devices')
    await userEvent.type(screen.getByLabelText('Find a device'), 'core')
    await waitFor(() =>
      expect(sent(m.workspace).at(-1)).toEqual({
        mode: 'devices',
        page: 0,
        focus: undefined,
        children: {},
        term: 'core',
        freshness: 10,
      }),
    )
    expect(sent(m.workspace).filter((o) => o.term && o.term !== 'core')).toEqual([])
  })
})

describe('network', () => {
  it.each(['org-2', null])('offers maps before the first device only in one organization (%s)', async (tenant) => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    useUIStore.setState({ selectedTenantId: tenant })
    const m = setup({ answer: () => index({ total: 0 }) })
    render(<FleetHome mode="network" />)
    await screen.findByText('No devices yet')
    expect(m.workspace.mock.calls[0][0]).toBe(tenant)
    const maps = screen.queryByRole('link', { name: 'Discovery & Dude maps ›' })
    if (tenant) {
      expect(maps).toHaveAttribute('href', '/topology')
      expect(maps).toHaveAttribute('data-search', '{"map":true}')
    } else {
      expect(maps).toBeNull()
    }
  })
  it('renders the forest of recorded dependencies', async () => {
    const m = setup()
    const { container } = render(<FleetHome mode="network" focus="sw" />)
    expect(await screen.findByRole('heading', { level: 1, name: 'Topology' })).toBeVisible()
    expect(sent(m.workspace)).toEqual([{ mode: 'network', focus: 'sw', freshness: 10 }])
    expect(m.alerts).not.toHaveBeenCalled()
    expect(m.interfaces).not.toHaveBeenCalled()
    expect(screen.getByText('12 of 12 devices · 2 groups')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Discovery & Dude maps ›' })).toHaveAttribute(
      'data-search',
      '{"map":true}',
    )
    expect(screen.queryByLabelText('Status')).toBeNull()
    expect(container.querySelector('.ws-forest.map-paper')).not.toBeNull()
    expect(container.querySelector('.ws-inspector')).toBeNull()
    expect(container.querySelector('.ws-node.focused')).toHaveTextContent('switch-1')
    expect(screen.getByText('No recorded links')).toBeVisible()
    expect(picture(container)).toMatchSnapshot()
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(sent(m.workspace).at(-1)).toMatchObject({ children: { gw: 1 } }))
  })
  it('inspects the selected device when one group is in view', async () => {
    const one = page([{ root: gw, related: page([sw, pve], { total: 2 }) }])
    const m = setup({ answer: () => index({ branches: one }), rates: [rate('ether1', 1, 4000, 8000, then)] })
    const { container, unmount } = render(<FleetHome mode="network" focus="sw" />)
    expect(await screen.findByText('12 of 12 devices · 1 group')).toBeVisible()
    await screen.findByTestId('chart')
    const inspector = container.querySelector('.ws-inspector') as HTMLElement
    expect(within(inspector).getByRole('heading', { level: 2, name: 'switch-1' })).toBeVisible()
    expect(within(inspector).getByText('Last contact [2026-01-01T08:00:00Z]')).toBeVisible()
    expect(within(inspector).getByRole('heading', { name: 'Interface traffic' })).toBeVisible()
    expect(within(inspector).getByText('Minimum peak')).toBeVisible()
    expect(m.interfaces.mock.calls.map((c) => c[1])).toEqual(['sw'])
    expect(container.querySelector('.ws-investigation > section.ws-branch')).not.toBeNull()
    expect(container.querySelector('.ws-node')).toHaveAttribute('href', '/topology')
    expect(picture(container)).toMatchSnapshot()
    unmount()
    const root = render(<FleetHome mode="network" />)
    await screen.findByTestId('chart')
    expect(root.container.querySelector('.ws-inspector > .ws-line > h2')).toHaveTextContent('gateway-1')
    root.unmount()
    render(<FleetHome mode="network" focus="pve" />)
    expect(await screen.findByTestId('proxmox')).toHaveAttribute(
      'data-url',
      '/api/tenants/tenant/integrations/proxmox/device/pve',
    )
  })
  it('says when no group matches or the device is missing, and hides discovery without an organization', async () => {
    who.user = { id: 'root', tenant_id: null }
    who.admin = true
    setup({
      answer: () => index({ missing: true, branches: page<{ root: FleetDevice; related: FleetPage }>([]) }),
    })
    render(<FleetHome mode="network" />)
    expect(await screen.findByText('No matching devices')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('Device unavailable in this organization.')
    expect(screen.getByText('12 of 12 devices · 0 groups')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Map' })).toHaveAttribute('href', '/map')
    expect(screen.queryByRole('link', { name: /Discovery/ })).toBeNull()
    expect(
      screen.getByText(
        'Recorded dependencies. Select a device to inspect it. Filters keep its immediate connections in view.',
      ),
    ).toBeVisible()
  })
})
