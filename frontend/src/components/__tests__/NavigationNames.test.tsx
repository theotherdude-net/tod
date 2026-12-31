// The four destinations renamed in navigation carry the same name wherever a
// person reads it: page headings, breadcrumbs, quick links and help text.
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import configEditorSource from '@/components/config-editor/ConfigEditorPage.tsx?raw'
import firmwareSource from '@/components/firmware/UpgradeDialog.tsx?raw'
import overviewSource from '@/components/fleet/Overview.tsx?raw'
import credentialsSource from '@/components/settings/CredentialProfilesPage.tsx?raw'
import { api, metricsApi, tenantsApi, usersApi, type FleetDevice, type InventoryDevice, type UserMe } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { shortcuts } from '@/lib/shortcuts'
import { ConfigEditorPage } from '@/components/config-editor/ConfigEditorPage'
import { ProviderConfig } from '@/components/config-editor/ProviderConfig'
import { IntegrationCenter } from '@/components/fleet/IntegrationCenter'
import { PlaceTabs } from '@/components/layout/PlaceTabs'
import { DeviceInfo } from '@/components/map/DeviceMarker'
import { UserList } from '@/components/users/UserList'
import { Route as UsersRoute } from '@/routes/_authenticated/tenants/$tenantId/users'
import { Route as TopologyRoute } from '@/routes/_authenticated/topology'

vi.hoisted(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
})
vi.mock('@tanstack/react-router', () => ({
  Link: (props: { to: string; params?: Record<string, string>; search?: Record<string, string>; children: ReactNode }) => {
    let href = props.to
    for (const [key, value] of Object.entries(props.params ?? {})) href = href.replace(`$${key}`, value)
    if (props.search) href += `?${new URLSearchParams(props.search)}`
    const anchor: Record<string, unknown> = { ...props, href }
    for (const routerOnlyProp of ['to', 'params', 'search', 'state', 'activeOptions', 'activeProps']) delete anchor[routerOnlyProp]
    return <a {...anchor} />
  },
  useRouter: () => ({ navigate: vi.fn() }),
  useRouterState: () => '/topology',
  useLocation: () => undefined,
  useNavigate: () => vi.fn(),
  createFileRoute: () => (options: object) => ({
    ...options,
    useParams: () => ({ tenantId: 'org-1' }),
    useSearch: () => ({ map: true }),
  }),
}))
vi.mock('@/contexts/EventStreamContext', () => ({ useEventStreamContext: () => ({ connectionState: 'connected' }) }))
vi.mock('@/components/fleet/IntegrationPreview', () => ({ IntegrationPreview: () => null }))
vi.mock('@/components/network/TopologyMap', () => ({ TopologyMap: () => null }))
vi.mock('@/components/network/DudeMaps', () => ({ DudeMaps: () => null }))
vi.mock('@/components/fleet/Workspace', () => ({ FleetHome: () => null }))

const person = (role: string, tenant: string | null): UserMe => ({
  id: 'user-1', email: 'person@example.com', name: 'Example Networks', role, tenant_id: tenant, auth_version: 1,
})
const show = (ui: ReactNode, user = person('tenant_admin', 'org-1')) => {
  useAuth.setState({ user, isAuthenticated: true, isLoading: false })
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {ui}
    </QueryClientProvider>,
  )
}
const never = () => new Promise<never>(() => {})
type Page = { component: () => ReactNode }

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(never)
  vi.spyOn(metricsApi, 'inventory').mockResolvedValue([])
  vi.spyOn(tenantsApi, 'list').mockResolvedValue([])
  vi.spyOn(tenantsApi, 'get').mockImplementation(never)
  vi.spyOn(usersApi, 'list').mockResolvedValue([])
  vi.spyOn(usersApi, 'seats').mockImplementation(never)
})
afterEach(() => {
  cleanup()
  useAuth.setState(useAuth.getInitialState())
  useUIStore.setState(useUIStore.getInitialState())
  vi.restoreAllMocks()
})

it('names the topology page Topology among the pages of Network', () => {
  show(<PlaceTabs alertBadge={null} />)
  expect(screen.getByRole('link', { name: 'Topology' })).toHaveAttribute('href', '/topology')
  expect(screen.queryByRole('link', { name: 'Network' })).toBeNull()
})

it('leads the full map back to Topology', () => {
  const Topology = (TopologyRoute as unknown as Page).component
  show(<Topology />)
  expect(screen.getByRole('link', { name: 'Topology list' })).toHaveAttribute('href', '/topology')
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Topology map')
})

it('links from a device to its place in Topology', () => {
  expect(overviewSource).toMatch(/<Link to="\/topology" search=\{\{ device: selected\.id \}\}>\s*Topology\s*<\/Link>/)
})

it.each([
  ['a super admin who has not chosen an organization', person('super_admin', null)],
  ['a person choosing a device', person('operator', 'org-1')],
])('heads the configuration page Configuration for %s', async (_, user) => {
  show(<ConfigEditorPage />, user)
  expect(await screen.findByRole('heading', { level: 1, name: 'Configuration' })).toBeInTheDocument()
})

it('uses Configuration in every state of the configuration page', () => {
  expect(configEditorSource).not.toMatch(/Config editor</i)
  expect(configEditorSource).not.toMatch(/The config editor needs/)
  expect(configEditorSource.match(/<PageHeader>Configuration<\/PageHeader>/g)).toHaveLength(3)
  expect(configEditorSource).toContain('Configuration needs a live connection.')
})

it('heads a provider-managed device Configuration', () => {
  show(<ProviderConfig device={{ id: 'd1', hostname: 'ap-1' } as InventoryDevice} tenant="org-1" back={() => {}} />)
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Configuration · ap-1')
})

it('offers Configuration from a device on the map', () => {
  const device = { id: 'd1', tenant_id: 'org-1', hostname: 'gw-1', ip_address: '192.0.2.1', device_type: 'routeros' } as FleetDevice
  show(<DeviceInfo device={device} tenantId="org-1" status="online" maintenance={false} />)
  expect(screen.getByRole('link', { name: /^Configuration/ }))
    .toHaveAttribute('href', '/tenants/org-1/devices/d1?view=configure')
  expect(screen.queryByText(/Config Editor/)).toBeNull()
})

it('heads the connected services page Connected services', async () => {
  show(<IntegrationCenter />)
  expect(await screen.findByRole('heading', { level: 1, name: 'Connected services' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Integrations' })).toBeNull()
})

it('heads the people of an organization Users & access', async () => {
  show(<UserList tenantId="org-1" />)
  expect(await screen.findByRole('heading', { name: 'Users & access' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Users' })).toBeNull()
})

it('ends the breadcrumb to that page with Users & access', () => {
  const Users = (UsersRoute as unknown as Page).component
  const { container } = show(<Users />)
  const crumbs = container.querySelector('.text-xs')!
  expect(within(crumbs as HTMLElement).getByText('Users & access')).toBeInTheDocument()
})

it('names the pages the same way in the keyboard help', () => {
  const said = shortcuts.map(s => s.description)
  expect(said).toContain('Go to Topology')
  expect(said).toContain('Find a device in Devices or Topology')
  expect(said.filter(text => /Network/.test(text))).toEqual([])
})

it('links the firmware warning to the maintenance page', () => {
  expect(firmwareSource).toMatch(/<Link to="\/maintenance"[^>]*>\s*maintenance window\s*<\/Link>/)
})

it('points from Credential Profiles to Connected services', () => {
  expect(credentialsSource).toContain('href="/integrations">Connected services</a>')
})
