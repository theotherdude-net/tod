import { afterEach, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { Route } from '@/routes/_authenticated/tenants/$tenantId/devices/$deviceId'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}))

// What a configuration panel shows is not under test, only which list Configure offers.
vi.mock('@/components/config/InterfacesPanel', () => ({ InterfacesPanel: () => null }))
vi.mock('@/components/simple-config/categories/InternetSetupPanel', () => ({ InternetSetupPanel: () => null }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const Page = Route.options.component as () => ReactNode
// The route's own check of what the address may ask for.
const accept = Route.options.validateSearch as (search: Record<string, unknown>) => { view?: string }
const events = '/api/tenants/org/telemetry/events'
const sources = '/api/tenants/org/telemetry/sources'
const ownLog = '/api/tenants/org/devices/d1/logs'

/** The device page for one device, opened at a section named in the address. */
function open(device_type: string, view: string) {
  vi.spyOn(Route, 'useParams').mockReturnValue({ tenantId: 'org', deviceId: 'd1' } as never)
  vi.spyOn(Route, 'useSearch').mockReturnValue(accept({ view }) as never)
  vi.spyOn(Route, 'useNavigate').mockReturnValue(vi.fn() as never)
  const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/tenants/org/devices/d1')
      return { data: { id: 'd1', hostname: 'core-rtr-01', ip_address: '198.51.100.11', device_type, status: 'online', tags: [], groups: [] } }
    if (url === sources) return { data: { items: [], gaps: [], collector_enabled: true, collector_seen: null, as_of: new Date().toISOString() } }
    if (url === events) return { data: { items: [], next: null, searched_to: new Date().toISOString(), as_of: new Date().toISOString() } }
    if (String(url).endsWith('/alerts')) return { data: { items: [], total: 0 } }
    return { data: [] }
  })
  render(<Page />)
  return { asked: () => get.mock.calls.map((c) => c[0]) }
}
const section = async () => (await screen.findByRole<HTMLSelectElement>('combobox', { name: 'Device section' })).value

it('keeps an SNMP device on Logs when the address asks for it, with stored events alone', async () => {
  const { asked } = open('snmp', 'logs')
  expect(await section()).toBe('logs')
  expect(await screen.findByRole('searchbox', { name: 'Search messages' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'On router' })).toBeNull()
  await vi.waitFor(() => expect(asked()).toContain(events))
  expect(asked()).not.toContain(ownLog)
})

it('falls back to Overview for a section an SNMP device does not have', async () => {
  open('snmp', 'firewall')
  expect(await section()).toBe('overview')
})

it('gives a router the Logs section with the Stored / On router switch', async () => {
  open('routeros', 'logs')
  expect(await section()).toBe('logs')
  expect(await screen.findByRole('button', { name: 'On router' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Stored' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('option', { name: 'Wireless' })).toBeInTheDocument()
})
