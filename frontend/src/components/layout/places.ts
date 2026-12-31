import { useQuery } from '@tanstack/react-query'
import { metricsApi } from '@/lib/api'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export interface Page {
  label: string
  href: string
  /** Named beside the label when the page works for one vendor's devices only. */
  vendor?: string
  /** Kept from an earlier label, so tests and tools still find the entry. */
  testId?: string
}

export interface Place {
  name: 'Overview' | 'Network' | 'Changes' | 'Records' | 'Settings'
  /** Addresses that belong here and have no tab of their own. */
  also?: string[]
  pages: Page[]
}

export const pageTestId = (page: Page) =>
  page.testId ?? `nav-${page.label.toLowerCase().replace(/\s+/g, '-')}`

/** Where everything lives. Four places to work in, and Settings. */
export function usePlaces(): Place[] {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const superAdmin = isSuperAdmin(user)
  const admin = isTenantAdmin(user)
  const tenantId = superAdmin ? selected : user?.tenant_id
  const { data: fleet } = useQuery({
    // Which pages apply depends on device families, not live metric events.
    queryKey: ['navigation-families', tenantId],
    refetchInterval: 30000,
    enabled: Boolean(superAdmin || tenantId),
    queryFn: ({ signal }) => metricsApi.workspace(tenantId, { mode: 'overview' }, signal),
    staleTime: 30000,
  })
  const routers = !fleet?.total || !!fleet.groups.MikroTik
  const own = superAdmin ? null : user?.tenant_id
  const when = (shown: unknown, ...pages: Page[]) => (shown ? pages : [])
  const vendor = 'RouterOS'

  return [
    {
      name: 'Overview',
      pages: [{ label: 'Overview', href: '/' }, { label: 'Alerts', href: '/alerts' }, { label: 'Incidents', href: '/incidents' }],
    },
    {
      name: 'Network',
      pages: [
        { label: 'Devices', href: '/devices' },
        ...when(tenantId, { label: 'Sites', href: `/tenants/${tenantId}/sites` }),
        { label: 'Topology', href: '/topology', testId: 'nav-network' },
        { label: 'Map', href: '/map' },
        { label: 'Wireless', href: own ? `/tenants/${own}/wireless-links` : '/wireless' },
        { label: 'Traffic', href: '/traffic' },
        { label: 'Checks', href: '/checks' },
      ],
    },
    {
      name: 'Changes',
      also: ['/batch-config', '/operations'],
      pages: [
        ...when(routers || fleet?.groups.UniFi,
          { label: 'Configuration', href: '/config-editor', testId: 'nav-config-editor' }),
        ...when(routers,
          { label: 'Templates', href: '/templates', vendor },
          { label: 'Bulk commands', href: '/bulk-commands', vendor },
          { label: 'Firmware', href: '/firmware', vendor }),
        // Shown to every fleet as before; it signs and deploys to RouterOS devices only.
        { label: 'Certificates', href: '/certificates', vendor },
        { label: 'Maintenance', href: '/maintenance' },
      ],
    },
    {
      name: 'Records',
      pages: [
        { label: 'Reports', href: '/reports' },
        { label: 'Audit log', href: '/audit' },
        // Gated with the same helper the route itself uses, so the two cannot drift apart.
        ...when(admin, { label: 'Transparency', href: '/transparency' }),
      ],
    },
    {
      name: 'Settings',
      pages: [
        { label: 'Settings', href: '/settings' },
        { label: 'Alert rules', href: '/alert-rules' },
        ...when(admin, { label: 'Connected services', href: '/integrations', testId: 'nav-integrations' }),
        { label: 'VPN', href: '/vpn' },
        ...when(admin && user?.tenant_id,
          { label: 'Users & access', href: `/tenants/${user?.tenant_id}/users`, testId: 'nav-users' }),
        ...when(admin,
          { label: 'Organizations', href: '/tenants' },
          { label: 'Fleet health', href: '/fleet-health' }),
        ...when(superAdmin, { label: 'System health', href: '/system-health' }),
      ],
    },
  ]
}

const under = (path: string, href: string) => path === href || path.startsWith(href + '/')

/** The place and page an address belongs to. The longest match wins. */
export function locate(places: Place[], path: string): { place?: Place; page?: Page } {
  if (/^\/tenants\/[^/]+\/devices(?:\/|$)/.test(path)) path = '/devices'
  if (/^\/tenants\/[^/]+\/incidents\//.test(path)) path = '/incidents'
  if (/^\/tenants\/[^/]+\/sites(?:\/|$)/.test(path) && !places[1].pages.some((p) => p.label === 'Sites'))
    return { place: places[1] }
  // One page at two addresses, and a person's own tab knows only one of them.
  if (/^(\/wireless|\/tenants\/[^/]+\/wireless-links)$/.test(path))
    path = places[1].pages.find((p) => p.label === 'Wireless')?.href ?? path
  let found: { place?: Place; page?: Page } = {}
  for (const place of places) {
    for (const page of place.pages) {
      if (page.href === '/' ? path === '/' : under(path, page.href))
        if (page.href.length > (found.page?.href.length ?? 0)) found = { place, page }
    }
    if (!found.place && place.also?.some((href) => under(path, href))) found = { place }
  }
  return found
}
