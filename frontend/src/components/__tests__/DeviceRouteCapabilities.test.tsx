import { afterEach, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { render, screen, waitFor } from '@/test/test-utils'
import { api } from '@/lib/api'
import { Route } from '@/routes/_authenticated/tenants/$tenantId/devices/$deviceId'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}))
// The SSH control itself is not under test, only whether the page offers it.
vi.mock('@/components/fleet/SSHTerminal', () => ({ SSHTerminal: () => <button>SSH</button> }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const Page = Route.options.component as () => ReactNode
const accept = Route.options.validateSearch as (search: Record<string, unknown>) => { view?: string }
const device = '/api/tenants/org/devices/d1'
const capabilities = device + '/capabilities'
const backups = device + '/config/backups'

const REASON = {
  unsupported: 'Not offered for this kind of device.',
  unavailable: 'The device is not online.',
  denied: 'Your role or API key does not include this.',
}
/** The server's answer for a router, with the states named in `other` replacing "supported". */
const router = (other: Record<string, keyof typeof REASON> = {}) => ({
  provider: 'routeros',
  capabilities: ['inventory', 'alerts', 'configuration', 'backups', 'terminal', 'firmware'].map((id) => {
    const state: string = other[id] ?? 'supported'
    return { id, state, reason: state === 'supported' ? null : REASON[state as keyof typeof REASON] }
  }),
})

function open(answer: unknown) {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() })
  vi.spyOn(Route, 'useParams').mockReturnValue({ tenantId: 'org', deviceId: 'd1' } as never)
  vi.spyOn(Route, 'useSearch').mockReturnValue(accept({ view: 'overview' }) as never)
  vi.spyOn(Route, 'useNavigate').mockReturnValue(vi.fn() as never)
  const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === device)
      return { data: { id: 'd1', hostname: 'core-rtr-01', ip_address: '198.51.100.11', device_type: 'routeros', routeros_version: '7.16', status: 'online', tags: [], groups: [] } }
    if (url === capabilities) {
      if (answer instanceof Error) throw answer
      return { data: answer }
    }
    if (String(url).endsWith('/alerts')) return { data: { items: [], total: 0 } }
    if (String(url).endsWith('/telemetry/sources')) return { data: { items: [], gaps: [], collector_enabled: true, collector_seen: null, as_of: new Date().toISOString() } }
    return { data: [] }
  })
  const { queryClient } = render(<Page />)
  const asked = (url: string) => get.mock.calls.filter((c) => c[0] === url).length
  const settled = async () => {
    await screen.findByRole('combobox', { name: 'Device section' })
    await waitFor(() => {
      expect(asked(capabilities)).toBe(1)
      expect(queryClient.isFetching()).toBe(0)
    })
  }
  return { asked, settled }
}

it('asks what the device can do once, with the device, and offers what the answer supports', async () => {
  const { asked, settled } = open(router())
  await settled()
  expect(await screen.findByRole('group', { name: 'Connect' })).toBeInTheDocument()
  await waitFor(() => expect(asked(backups)).toBe(1))
  expect(asked(capabilities)).toBe(1)
  expect(screen.queryByText(/Configuration is not available/)).toBeNull()
})

it('does not offer to connect when the answer refuses the terminal', async () => {
  const { asked, settled } = open(router({ terminal: 'denied' }))
  await settled()
  await waitFor(() => expect(screen.queryByRole('group', { name: 'Connect' })).toBeNull())
  expect(asked(capabilities)).toBe(1)
})

it('says in the server\'s words why configuration is not available', async () => {
  const { settled } = open(router({ configuration: 'unavailable' }))
  await settled()
  expect(await screen.findByText('Configuration is not available: The device is not online.')).toHaveAttribute('role', 'status')
})

it('does not ask for backups the answer refuses', async () => {
  const { asked, settled } = open(router({ backups: 'denied' }))
  await settled()
  expect(await screen.findByRole('group', { name: 'Connect' })).toBeInTheDocument()
  expect(asked(capabilities)).toBe(1)
  expect(asked(backups)).toBe(0)
})

it.each([
  ['the route is missing', Object.assign(new Error('x'), { isAxiosError: true, response: { status: 404 } })],
  ['the answer is not the agreed shape', []],
])('offers what it offered before when %s', async (_case, answer) => {
  const { asked, settled } = open(answer)
  await settled()
  expect(await screen.findByRole('group', { name: 'Connect' })).toBeInTheDocument()
  await waitFor(() => expect(asked(backups)).toBe(1))
  expect(screen.queryByText(/Configuration is not available/)).toBeNull()
})
