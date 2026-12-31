// What navigation must keep however its entries are grouped: the destinations
// each role can reach, the identifiers tests use, the routes old links open,
// the command names and the keyboard shortcuts.
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import routeTreeSource from '@/routeTree.gen.ts?raw'
import { useAuth } from '@/lib/auth'
import { tenantsApi, metricsApi, type UserMe } from '@/lib/api'
import { useUIStore } from '@/lib/store'
import { shortcuts } from '@/lib/shortcuts'
import { useCommandPalette } from '@/components/command-palette/useCommandPalette'
import { CommandPalette } from '@/components/command-palette/CommandPalette'
import { Route as AuthenticatedRoute } from '@/routes/_authenticated'
import { TopBar } from './TopBar'
import { PlaceTabs } from './PlaceTabs'

// The interface store binds to browser storage when it is first imported.
const { navigate, at } = vi.hoisted(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
  return { navigate: vi.fn(), at: { pathname: '/' } }
})

vi.mock('@tanstack/react-router', () => ({
  Link: (props: { to: string; children: ReactNode; activeOptions?: unknown }) => {
    const anchor: Record<string, unknown> = { ...props, href: props.to }
    for (const routerOnlyProp of ['to', 'activeOptions']) delete anchor[routerOnlyProp]
    return <a {...anchor} />
  },
  useRouterState: (o?: { select?: (s: unknown) => unknown }) => {
    const state = { location: at, matches: [] }
    return o?.select ? o.select(state) : state
  },
  useRouter: () => ({ navigate, state: { location: at } }),
  useNavigate: () => navigate,
  createFileRoute: () => (options: unknown) => options,
  redirect: (to: unknown) => to,
  Outlet: () => null,
  Navigate: () => null,
}))
vi.mock('@/components/layout/AppLayout', () => ({ AppLayout: () => null }))
vi.mock('@/hooks/useEventStream', () => ({
  useEventStream: () => ({ connectionState: 'connected', lastConnectedAt: null, reconnect: () => {} }),
}))
vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => {} }))
vi.mock('@/contexts/EventStreamContext', async (original) => ({
  ...(await original<object>()), useEventStreamContext: () => ({ connectionState: 'connected' }),
}))

const ORG = 'org-1'
type Role = 'super_admin' | 'tenant_admin' | 'operator' | 'viewer'
const person = (role: Role): UserMe => ({
  id: `user-${role}`, email: `${role}@example.com`, name: 'Example Networks', role,
  tenant_id: role === 'super_admin' ? null : ORG, auth_version: 1,
})

// A fleet answer holding only the device families named.
const fleetOf = (...families: string[]) => ({
  total: families.length, issues: 0,
  groups: Object.fromEntries(families.map(f => [f, { count: 1, issues: 0 }])),
})

function show(ui: ReactNode, role: Role, families: string[] | null, selected: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const tenant = role === 'super_admin' ? selected : ORG
  if (families) client.setQueryData(['navigation-families', tenant], fleetOf(...families))
  useAuth.setState({ user: person(role), isAuthenticated: true, isLoading: false })
  useUIStore.setState({ selectedTenantId: selected })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.spyOn(tenantsApi, 'list').mockResolvedValue([])
  vi.spyOn(metricsApi, 'workspace').mockReturnValue(new Promise(() => {}))
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})
afterEach(() => {
  cleanup()
  navigate.mockReset()
  at.pathname = '/'
  useAuth.setState(useAuth.getInitialState())
  useUIStore.setState(useUIStore.getInitialState())
  useCommandPalette.setState({ open: false })
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

// ─── Places ─────────────────────────────────────────────────────────────────

// Identifier and destination of every entry, as shipped before regrouping.
const everyone: Record<string, string> = {
  'nav-overview': '/',
  'nav-devices': '/devices',
  'nav-alerts': '/alerts',
  'nav-incidents': '/incidents',
  'nav-checks': '/checks',
  'nav-traffic': '/traffic',
  'nav-map': '/map',
  'nav-network': '/topology',
  'nav-config-editor': '/config-editor',
  'nav-templates': '/templates',
  'nav-firmware': '/firmware',
  'nav-bulk-commands': '/bulk-commands',
  'nav-certificates': '/certificates',
  'nav-vpn': '/vpn',
  'nav-alert-rules': '/alert-rules',
  'nav-maintenance': '/maintenance',
  'nav-settings': '/settings',
  'nav-audit-log': '/audit',
  'nav-reports': '/reports',
}
const inOneOrganization = {
  'nav-sites': `/tenants/${ORG}/sites`,
  'nav-wireless': `/tenants/${ORG}/wireless-links`,
}
const admins = {
  'nav-integrations': '/integrations',
  'nav-fleet-health': '/fleet-health',
  'nav-organizations': '/tenants',
  'nav-transparency': '/transparency',
}
const reachable: Record<Role, Record<string, string>> = {
  viewer: { ...everyone, ...inOneOrganization },
  operator: { ...everyone, ...inOneOrganization },
  tenant_admin: { ...everyone, ...inOneOrganization, ...admins, 'nav-users': `/tenants/${ORG}/users` },
  super_admin: { ...everyone, ...admins, 'nav-sites': `/tenants/${ORG}/sites`, 'nav-wireless': '/wireless', 'nav-system-health': '/system-health' },
}
// A super admin who has chosen an organization reaches its sites the way its people do.
it('gives a super admin the sites of the organization they chose', () => {
  const network = walk('super_admin', ['MikroTik'], ORG).Network
  expect(network.find(p => p.id === 'nav-sites')?.href).toBe(`/tenants/${ORG}/sites`)
  expect(walk('super_admin', ['MikroTik'], null).Network.map(p => p.id)).not.toContain('nav-sites')
})

const routerOnly = ['nav-templates', 'nav-firmware', 'nav-bulk-commands']
const fleets: [string, string[] | null, string[]][] = [
  ['before the fleet is known', null, []],
  ['an empty fleet', [], []],
  ['a fleet with MikroTik devices', ['MikroTik', 'SNMP'], []],
  ['a fleet with UniFi and no MikroTik devices', ['UniFi', 'SNMP'], routerOnly],
  ['a fleet with neither MikroTik nor UniFi devices', ['SNMP'], [...routerOnly, 'nav-config-editor']],
]
const roles = Object.keys(reachable) as Role[]
const Frame = () => <><TopBar alertBadge={null} /><PlaceTabs alertBadge={null} /></>
const main = () => within(screen.getByRole('navigation', { name: 'Main' }))
const tabs = (name: string) => within(screen.getByRole('navigation', { name })).getAllByRole('link')

/** Goes to each place as a person would, and lists the pages found there. */
function walk(role: Role, families: string[] | null, selected: string | null = null) {
  at.pathname = '/'
  const first = show(<Frame />, role, families, selected)
  const doors: [string, string][] = main().getAllByRole('link')
    .map(a => [a.textContent!, a.getAttribute('href')!])
  doors.push(['Settings', screen.getByRole('link', { name: 'Settings' }).getAttribute('href')!])
  first.unmount()
  return Object.fromEntries(doors.map(([name, href]) => {
    at.pathname = href
    const page = show(<Frame />, role, families, selected)
    const pages = tabs(name).map(a => ({
      id: a.getAttribute('data-testid')!, href: a.getAttribute('href')!, text: a.textContent!,
      current: a.getAttribute('aria-current') === 'page',
    }))
    page.unmount()
    return [name, pages]
  }))
}

describe.each(roles)('places for %s', role => {
  it.each(fleets)('reach the same destinations with %s', (_, families, hidden) => {
    const found = Object.values(walk(role, families, role === 'super_admin' ? ORG : null)).flat()
    const expected = Object.entries(reachable[role]).filter(([id]) => !hidden.includes(id))
    expect(Object.fromEntries(found.map(p => [p.id, p.href]))).toEqual(Object.fromEntries(expected))
    expect(found).toHaveLength(expected.length) // each page is in one place only
  })

  it('open on their first page, which is marked', () => {
    for (const pages of Object.values(walk(role, ['MikroTik'], role === 'super_admin' ? ORG : null)))
      expect(pages.map(p => p.current)).toEqual(pages.map((_, i) => i === 0))
  })

  it('keep sign out and About under Account', async () => {
    show(<Frame />, role, ['MikroTik'])
    await userEvent.setup().click(screen.getByRole('button', { name: 'Account' }))
    expect(screen.getByRole('menuitem', { name: 'Sign out' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /^About/ })).toHaveAttribute('href', '/about')
  })
})

it('gives a super admin with no organization chosen the same pages, but no one organization\'s sites', () => {
  const found = Object.values(walk('super_admin', ['MikroTik'])).flat().map(p => p.href)
  expect([...found, `/tenants/${ORG}/sites`].sort()).toEqual(Object.values(reachable.super_admin).sort())
})

// ─── Routes ─────────────────────────────────────────────────────────────────

const registered = new Set(
  routeTreeSource
    .slice(routeTreeSource.indexOf('interface FileRoutesByFullPath'), routeTreeSource.indexOf('interface FileRoutesByTo'))
    .match(/'[^']+'(?=:)/g)!
    .map(path => path.slice(1, -1)),
)

it('keeps every address that an old link or bookmark may hold', () => {
  const shipped = [
    '/', '/forgot-password', '/login', '/privacy', '/reset-password', '/terms', '/about',
    '/alert-rules', '/alerts', '/audit', '/batch-config', '/bulk-commands', '/certificates',
    '/checks', '/config-editor', '/devices', '/firmware', '/fleet-health', '/integrations',
    '/maintenance', '/map', '/operations', '/reports', '/settings', '/setup', '/system-health',
    '/templates', '/topology', '/traffic', '/transparency', '/vpn', '/wireless',
    '/settings/api-keys', '/settings/credentials', '/settings/snmp-profiles', '/tenants/',
    '/tenants/$tenantId/users', '/tenants/$tenantId/wireless-links', '/tenants/$tenantId/',
    '/tenants/$tenantId/devices/$deviceId', '/tenants/$tenantId/devices/add',
    '/tenants/$tenantId/devices/adopt', '/tenants/$tenantId/devices/scan',
    '/tenants/$tenantId/sites/$siteId', '/tenants/$tenantId/devices/', '/tenants/$tenantId/sites/',
  ]
  expect(shipped.filter(path => !registered.has(path))).toEqual([])
})

it.each(roles)('points every %s page at a registered route', role => {
  const found = Object.values(walk(role, ['MikroTik'], role === 'super_admin' ? ORG : null)).flat()
  const unknown = found.map(p => p.href).filter(href => {
    const path = href.replace(`/tenants/${ORG}`, '/tenants/$tenantId')
    return !registered.has(path) && !registered.has(path + '/')
  })
  expect(unknown).toEqual([])
})

// ─── Command palette ────────────────────────────────────────────────────────

const pages: Record<string, string> = {
  Overview: '/',
  Devices: '/devices',
  Topology: '/topology',
  Map: '/map',
  Configuration: '/config-editor',
  'RouterOS Templates': '/templates',
  Firmware: '/firmware',
  Alerts: '/alerts',
  Incidents: '/incidents',
  Checks: '/checks',
  'Alert Rules': '/alert-rules',
  Maintenance: '/maintenance',
  Settings: '/settings',
}
const mine = { ...pages, Sites: `/tenants/${ORG}/sites` }
const commands: Record<Role, Record<string, string>> = {
  viewer: mine,
  operator: mine,
  tenant_admin: { ...mine, 'Users & access': `/tenants/${ORG}/users`, Organizations: '/tenants' },
  super_admin: { ...pages, Organizations: '/tenants' },
}

describe.each(roles)('command palette for %s', role => {
  it('opens the same page for each command name', () => {
    useCommandPalette.setState({ open: true })
    show(<CommandPalette />, role, null)
    const group = screen.getByRole('group', { name: 'Pages' })
    const names = within(group).getAllByRole('option').map(o => o.querySelector('span')!.textContent)
    expect(names.sort()).toEqual(Object.keys(commands[role]).sort())
    for (const [name, href] of Object.entries(commands[role])) {
      act(() => useCommandPalette.setState({ open: true }))
      const option = within(screen.getByRole('group', { name: 'Pages' }))
        .getAllByRole('option').find(o => o.querySelector('span')!.textContent === name)!
      fireEvent.click(option)
      expect(navigate).toHaveBeenLastCalledWith({ to: href })
    }
  })
})

describe('earlier command names', () => {
  const found = () => within(screen.getByRole('group', { name: 'Pages' })).queryAllByRole('option')
    .map(o => o.querySelector('span')!.textContent)

  it.each([
    ['Network', 'Topology', '/topology'],
    ['Config Editor', 'Configuration', '/config-editor'],
    ['Add site', 'Sites', `/tenants/${ORG}/sites`],
    ['Users', 'Users & access', `/tenants/${ORG}/users`],
  ])('%s still finds %s', async (old, name, href) => {
    useCommandPalette.setState({ open: true })
    show(<CommandPalette />, 'tenant_admin', null)
    await userEvent.setup().type(screen.getByRole('combobox'), old)
    expect(found()).toContain(name)
    fireEvent.click(within(screen.getByRole('group', { name: 'Pages' }))
      .getAllByRole('option').find(o => o.querySelector('span')!.textContent === name)!)
    expect(navigate).toHaveBeenLastCalledWith({ to: href })
  })

  it('narrows the list to what was typed', async () => {
    useCommandPalette.setState({ open: true })
    show(<CommandPalette />, 'tenant_admin', null)
    await userEvent.setup().type(screen.getByRole('combobox'), 'Network')
    expect(found()).not.toContain('Firmware')
    await userEvent.setup().type(screen.getByRole('combobox'), 'zzqx')
    expect(screen.queryByRole('group', { name: 'Pages' })?.querySelectorAll('[role=option]').length ?? 0).toBe(0)
  })
})

// ─── Keyboard ───────────────────────────────────────────────────────────────

describe('keyboard shortcuts', () => {
  const Layout = (AuthenticatedRoute as unknown as { component: () => ReactNode }).component
  const press = (key: string) => fireEvent.keyDown(document.body, { key })

  it.each([
    ['d', '/', 'Go to Overview'],
    ['v', '/devices', 'Go to Devices'],
    ['a', '/alerts', 'Go to Alerts'],
    ['t', '/topology', 'Go to Topology'],
    ['f', '/firmware', 'Go to Firmware'],
  ])('g then %s goes to %s', (key, to, description) => {
    show(<Layout />, 'viewer', null)
    press('g')
    press(key)
    expect(navigate).toHaveBeenCalledWith({ to })
    expect(shortcuts).toContainEqual({ key: `g ${key}`, description, category: 'navigation' })
  })
})

// ─── Grouping ───────────────────────────────────────────────────────────────

const forAdmins = (role: Role, ...ids: string[]) => (role === 'viewer' || role === 'operator' ? [] : ids)
const grouped = (role: Role) => ({
  Overview: ['nav-overview', 'nav-alerts', 'nav-incidents'],
  Network: [
    'nav-devices', 'nav-sites', 'nav-network', 'nav-map',
    'nav-wireless', 'nav-traffic', 'nav-checks',
  ],
  Changes: [
    'nav-config-editor', 'nav-templates', 'nav-bulk-commands', 'nav-firmware', 'nav-certificates',
    'nav-maintenance',
  ],
  Records: ['nav-reports', 'nav-audit-log', ...forAdmins(role, 'nav-transparency')],
  Settings: [
    'nav-settings', 'nav-alert-rules', ...forAdmins(role, 'nav-integrations'), 'nav-vpn',
    ...(role === 'tenant_admin' ? ['nav-users'] : []),
    ...forAdmins(role, 'nav-organizations', 'nav-fleet-health'),
    ...(role === 'super_admin' ? ['nav-system-health'] : []),
  ],
})

describe('grouping', () => {
  it.each(roles)('files every %s page in one of the five places', role => {
    const found = walk(role, ['MikroTik'], role === 'super_admin' ? ORG : null)
    expect(Object.fromEntries(Object.entries(found).map(([name, pages]) => [name, pages.map(p => p.id)])))
      .toEqual(grouped(role))
  })

  it('shows the approved wording on pages whose identifiers keep the earlier one', () => {
    const named = Object.fromEntries(Object.values(walk('tenant_admin', ['MikroTik'])).flat().map(p => [p.id, p.text]))
    expect(named).toMatchObject({
      'nav-network': 'Topology', 'nav-config-editor': 'Configuration',
      'nav-integrations': 'Connected services', 'nav-users': 'Users & access',
    })
  })

  it('names the vendor, for a reader, on pages that work for RouterOS only', () => {
    const pages = Object.values(walk('viewer', ['MikroTik', 'UniFi'])).flat()
    expect(pages.filter(p => /RouterOS/.test(p.text)).map(p => p.text)).toEqual([
      'Templates RouterOS', 'Bulk commands RouterOS', 'Firmware RouterOS', 'Certificates RouterOS',
    ])
  })

  it('keeps Certificates for a fleet without MikroTik devices', () => {
    expect(walk('viewer', ['UniFi']).Changes.map(p => p.id))
      .toEqual(['nav-config-editor', 'nav-certificates', 'nav-maintenance'])
  })

  it('opens Changes on the first page a fleet can use', () => {
    expect(walk('viewer', ['SNMP']).Changes[0]).toMatchObject({ id: 'nav-certificates', current: true })
  })

  it('names the vendor on the firmware command', () => {
    useCommandPalette.setState({ open: true })
    show(<CommandPalette />, 'viewer', null)
    const pagesGroup = screen.getByRole('group', { name: 'Pages' })
    expect(within(pagesGroup).getByRole('option', { name: /^Firmware/ })).toHaveTextContent('RouterOS')
    expect(within(pagesGroup).getByRole('option', { name: /Templates/ })).toHaveTextContent('RouterOS')
  })
})

// ─── Reading and keyboard order ─────────────────────────────────────────────

describe('navigation without a mouse', () => {
  it.each([
    ['/checks', 'Network', 'nav-checks'],
    ['/', 'Overview', 'nav-overview'],
    ['/settings/api-keys', 'Settings', 'nav-settings'],
    ['/maintenance', 'Changes', 'nav-maintenance'],
    [`/tenants/${ORG}/sites/site-1`, 'Network', 'nav-sites'],
    [`/tenants/${ORG}/incidents/incident-1`, 'Overview', 'nav-incidents'],
    [`/tenants/${ORG}/users`, 'Settings', 'nav-users'],
    ['/tenants', 'Settings', 'nav-organizations'],
  ])('announces %s in %s', (pathname, place, id) => {
    at.pathname = pathname
    show(<Frame />, 'tenant_admin', ['MikroTik'])
    expect(tabs(place).filter(a => a.hasAttribute('aria-current')).map(a => a.getAttribute('data-testid')))
      .toEqual([id])
    const lit = screen.getAllByRole('link').filter(a => /^place-/.test(a.getAttribute('data-testid') ?? '') && a.hasAttribute('aria-current'))
    expect(lit).toEqual([screen.getByTestId(`place-${place.toLowerCase()}`)])
  })

  it('leaves the tabs to a device on its own page, inside Network', () => {
    at.pathname = `/tenants/${ORG}/devices/device-1`
    show(<Frame />, 'viewer', ['MikroTik'])
    expect(screen.getByTestId('place-network')).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByRole('navigation', { name: 'Network' })).toBeNull()
  })

  it.each(['/wireless', `/tenants/${ORG}/wireless-links`])('shows Wireless as open at %s for everyone', (path) => {
    for (const role of ['viewer', 'super_admin'] as const) {
      at.pathname = path
      const { unmount } = show(<Frame />, role, ['MikroTik'])
      expect(screen.getByTestId('place-network')).toHaveAttribute('aria-current', 'page')
      expect(screen.getByRole('link', { name: 'Wireless' })).toHaveAttribute('aria-current', 'page')
      unmount()
    }
  })

  it('keeps an address without a tab in its place', () => {
    at.pathname = '/batch-config'
    show(<Frame />, 'viewer', ['MikroTik'])
    expect(screen.getByTestId('place-changes')).toHaveAttribute('aria-current', 'page')
  })

  it('tabs through the bar and then the pages, in reading order', async () => {
    const { container } = show(<Frame />, 'tenant_admin', ['MikroTik'])
    const order = [...container.querySelectorAll<HTMLElement>('a, button')]
    expect(order.filter(el => el.hasAttribute('tabindex'))).toEqual([])
    expect(order.map(el => el.getAttribute('aria-label') ?? el.textContent)).toEqual([
      'The Other Dude, overview', 'Overview', 'Network', 'Changes', 'Records', 'Search',
      expect.stringMatching(/^Use (light|dark) appearance$/), 'Settings', 'Account', 'Overview', 'Alerts', 'Incidents',
    ])
    const user = userEvent.setup()
    for (const el of order) {
      await user.tab()
      expect(el).toHaveFocus()
    }
  })

  it('opens search from the bar', async () => {
    show(<Frame />, 'viewer', ['MikroTik'])
    await userEvent.setup().click(screen.getByRole('button', { name: 'Search' }))
    expect(useCommandPalette.getState().open).toBe(true)
  })
})
