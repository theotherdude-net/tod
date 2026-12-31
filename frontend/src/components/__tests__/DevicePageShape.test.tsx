import { CONFIGURE_SECTIONS } from '@/components/simple-config/deviceSections'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import type { ReactNode } from 'react'
import userEvent from '@testing-library/user-event'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { Route } from '@/routes/_authenticated/tenants/$tenantId/devices/$deviceId'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  // The configuration panels ask the router for these. No router is mounted here.
  useBlocker: () => ({ status: 'idle' }),
  useParams: () => ({ tenantId: 'org', deviceId: 'd1' }),
  Link: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}))
// The connection implementations are not under test, only which the page offers and in what order.
vi.mock('@/components/fleet/RemoteWinBoxButton', () => ({ RemoteWinBoxButton: () => <button>WinBox in browser</button> }))
vi.mock('@/components/fleet/SSHTerminal', () => ({ SSHTerminal: () => <button>SSH</button> }))
// What these sections show is not under test, only which section the page opens.
vi.mock('@/components/monitoring/InterfacesTab', () => ({ InterfacesTab: () => null }))
vi.mock('@/components/network/ClientsTab', () => ({ ClientsTab: () => null }))
vi.mock('@/components/config/SwitchPortManager', () => ({ SwitchPortManager: () => null }))

afterEach(() => {
  // Take the page down before its stand-ins go, or it renders once more without them.
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  useAuth.setState(useAuth.getInitialState())
})

const Page = Route.options.component as () => ReactNode
// The route's own check of what the address may ask for.
const accept = Route.options.validateSearch as (search: Record<string, unknown>) => { view?: string; section?: string }
const base = '/api/tenants/org/devices/d1'

// The server's six capabilities, always in this order. Only a router has the last four.
const EVERY = ['inventory', 'alerts', 'configuration', 'backups', 'terminal', 'firmware']
const ANY_KIND = ['inventory', 'alerts']
const KNOWN = ['routeros', 'snmp', 'unifi', 'proxmox']
const REASON: Record<string, string> = {
  denied: 'Your role or API key does not include this.',
  unavailable: 'The device is not online.',
  unknown: 'TOD does not recognize this kind of device.',
  unsupported: 'Not offered for this kind of device.',
}
/** The server's answer for one kind of device, with the states named in `other` replacing its own. */
function answerFor(provider: string, other: Record<string, string> = {}) {
  return {
    provider,
    capabilities: EVERY.map((id) => {
      const own = ANY_KIND.includes(id) || provider === 'routeros' ? 'supported' : KNOWN.includes(provider) ? 'unsupported' : 'unknown'
      const state = other[id] ?? own
      return { id, state, reason: state === 'supported' ? null : REASON[state] }
    }),
  }
}

const KIND: Record<string, object> = {
  routeros: { device_type: 'routeros', routeros_version: '7.16', model: 'CCR2004-16G-2S+' },
  snmp: { device_type: 'snmp', snmp_version: 'v2c' },
  unifi: { device_type: 'snmp', unifi_linked: true },
  proxmox: { device_type: 'proxmox' },
  unknown: { device_type: 'mystery' },
}

type Opening = { assigned?: boolean; tls_mode?: string; view?: string; section?: string; answer?: unknown; stored?: Record<string, string>; role?: string; status?: string }

/** The device page for one kind of device, opened at the address and with the browser's store given. */
function open(provider: string, { view, section, answer = answerFor(provider), stored = {}, role = 'tenant_admin', status = 'online', tls_mode, assigned }: Opening = {}) {
  useAuth.setState({ user: { id: 'u1', email: 'admin@example.test', role, tenant_id: 'org' } as never, isAuthenticated: true, isLoading: false })
  const store = { getItem: vi.fn((key: string) => stored[key] ?? null), setItem: vi.fn(), removeItem: vi.fn() }
  vi.stubGlobal('localStorage', store)
  const go = vi.fn()
  vi.spyOn(Route, 'useParams').mockReturnValue({ tenantId: 'org', deviceId: 'd1' } as never)
  vi.spyOn(Route, 'useSearch').mockReturnValue(accept({ view, section }) as never)
  vi.spyOn(Route, 'useNavigate').mockReturnValue(go as never)
  const groups = [{ id: 'old-groups', name: 'Main branch' }, { id: 'new-groups', name: 'North branch' }]
  const tags = [{ id: 'old-tags', name: 'Indoor', color: '#406284' }, { id: 'new-tags', name: 'Outdoor', color: '#285147' }]
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/tenants/org/device-groups') return { data: assigned ? groups : [] }
    if (url === '/api/tenants/org/device-tags') return { data: assigned ? tags : [] }
    if (url === base)
      return { data: { id: 'd1', hostname: 'core-rtr-01', ip_address: '198.51.100.11', status,
        tags: assigned ? [tags[0]] : [], groups: assigned ? [groups[0]] : [], ...KIND[provider], ...(tls_mode && { tls_mode }) } }
    if (url === base + '/capabilities') {
      if (answer instanceof Error) throw answer
      return { data: answer }
    }
    if (String(url).endsWith('/alerts')) return { data: { items: [], total: 0 } }
    if (String(url).endsWith('/sites')) return { data: { sites: [] } }
    if (String(url).endsWith('/config-editor/browse')) return { data: { entries: [] } }
    if (String(url).endsWith('/telemetry/sources')) return { data: { items: [], gaps: [], collector_enabled: true, collector_seen: null, as_of: new Date().toISOString() } }
    if (String(url).endsWith('/telemetry/events')) return { data: { items: [], next: null, searched_to: new Date().toISOString(), as_of: new Date().toISOString() } }
    return { data: [] }
  })
  const { queryClient } = render(<Page />)
  const waitForCapabilities = () => waitFor(() => {
    expect(queryClient.getQueryState(['device-capabilities', 'org', 'd1'])?.status).toBe('success')
    expect(queryClient.isFetching()).toBe(0)
  })
  return { go, store, queryClient, waitForCapabilities }
}

const chooser = () => screen.findByRole<HTMLSelectElement>('combobox', { name: 'Device section' })
const sections = async () => [...(await chooser()).options].map((option) => option.value)
/** Once the capability answer has been used: the Connect group for a router, else the header. */
const connect = () => screen.findByRole('group', { name: 'Connect' })
/** The way offered first, then the others behind the arrow. */
const ways = async () => {
  const first = within(await connect()).getAllByRole('button')[0].textContent
  await userEvent.click(screen.getByRole('button', { name: 'Other ways to connect' }))
  const all = screen.getAllByRole('menuitem').map((item) => item.firstElementChild!.firstChild!.textContent)
  await userEvent.keyboard('{Escape}')
  return [first, ...all.filter((name) => name !== first)]
}

const MONITOR = ['overview', 'health', 'traffic', 'alerts', 'details', 'logs']
// Every address the page answered before Configure became one entry. Each must still open its section.
const OLD_CONFIGURE = [
  'interfaces', 'ports', 'bridge-ports', 'bridge-vlans',
  'addresses', 'routes', 'arp', 'pools', 'dns', 'dhcp', 'dhcp-client',
  'firewall', 'mangle', 'addr-lists', 'conntrack',
  'wifi', 'queues', 'ppp', 'ipsec', 'vpn',
  'system', 'users', 'services', 'scripts', 'snmp',
  'net-tools', 'clients', 'config',
]

function supportSelectScrolling() {
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
}

async function choosePlain(key: 'Enter' | 'Space') {
  supportSelectScrolling()
  const update = vi.spyOn(api, 'put').mockResolvedValue({ data: null })
  const user = userEvent.setup()
  open('routeros', { view: 'details', role: 'super_admin', tls_mode: 'auto' })
  const mode = await screen.findByTestId('select-tls-mode')
  mode.focus()
  await user.keyboard('{ArrowDown}')
  const plain = await screen.findByRole('option', { name: 'Plain-Text' })
  await user.keyboard('{End}')
  await waitFor(() => expect(plain).toHaveFocus())
  if (key === 'Enter') {
    // A browser can carry an unhandled Enter over to the newly focused Cancel button.
    expect.soft(fireEvent.keyDown(plain, { key, code: key })).toBe(false)
  } else {
    await user.keyboard(' ')
  }
  const dialog = await screen.findByRole('dialog', { name: 'Enable Plain-Text Connection?' })
  await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus())
  expect(update).not.toHaveBeenCalled()
  return { user, update, mode, dialog }
}

describe('plain connection warning', () => {
  it('keeps the warning open after Enter and returns to the selector on Escape', async () => {
    const { user, update, mode, dialog } = await choosePlain('Enter')
    expect(dialog).toHaveAccessibleDescription(/Plain-text mode sends credentials and all data unencrypted .*do not support TLS at all/)
    await user.keyboard('{Escape}')
    await waitFor(() => expect(mode).toHaveFocus())
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(mode).toHaveTextContent('Auto (recommended)')
    expect(update).not.toHaveBeenCalled()
  })

  it('requires a separate confirmation after choosing the mode with Space', async () => {
    const { user, update, dialog } = await choosePlain('Space')
    await user.click(within(dialog).getByRole('button', { name: 'Enable Plain-Text' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(update).toHaveBeenCalledTimes(1)
    expect(update).toHaveBeenCalledWith(base, { tls_mode: 'plain' })
  })

  it('keeps the warning and current mode when the update fails', async () => {
    const { user, update, mode, dialog } = await choosePlain('Space')
    let fail!: (error: Error) => void
    update.mockImplementationOnce(() => new Promise<never>((_, reject) => { fail = reject }))
    const enable = within(dialog).getByRole('button', { name: 'Enable Plain-Text' })
    await user.click(enable)
    await waitFor(() => expect(enable).toBeDisabled())
    fail(new Error('Could not save'))
    await waitFor(() => expect(enable).toBeEnabled())
    expect(dialog).toBeVisible()
    expect(mode).toHaveTextContent('Auto (recommended)')
    expect(update).toHaveBeenCalledTimes(1)
  })

  it('still applies CA Verified with Enter and no plain connection warning', async () => {
    supportSelectScrolling()
    const update = vi.spyOn(api, 'put').mockResolvedValue({ data: null })
    const user = userEvent.setup()
    open('routeros', { view: 'details', role: 'admin', tls_mode: 'auto' })
    const mode = await screen.findByTestId('select-tls-mode')
    mode.focus()
    await user.keyboard('{ArrowDown}')
    const option = await screen.findByRole('option', { name: 'CA Verified' })
    await waitFor(() => expect(screen.getByRole('option', { name: 'Auto (recommended)' })).toHaveFocus())
    await user.keyboard('{ArrowDown}')
    await waitFor(() => expect(option).toHaveFocus())
    await user.keyboard('{Enter}')
    await waitFor(() => expect(update).toHaveBeenCalledWith(base, { tls_mode: 'portal_ca' }))
    expect(update).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each(['viewer', 'operator'])('keeps the selector hidden for %s', async role => {
    open('routeros', { view: 'details', role, tls_mode: 'auto' })
    expect(await screen.findByText('TLS Mode')).toBeVisible()
    expect(screen.queryByTestId('select-tls-mode')).toBeNull()
  })
})

describe('groups and tags in Details', () => {
  it.each(['routeros', 'snmp', 'unifi', 'unknown'])('shows %s assignments to viewers without loading edit lists', async (provider) => {
    open(provider, { view: 'details', role: 'viewer', assigned: true })
    expect(await screen.findByText('Main branch')).toBeVisible()
    expect(screen.getByText('Indoor')).toBeVisible()
    expect(screen.queryByTitle('Remove from group')).toBeNull()
    expect(screen.queryByTitle('Remove tag')).toBeNull()
    expect(screen.queryByText(/Add (to group|tag)\.\.\./)).toBeNull()
    expect(vi.mocked(api.get).mock.calls.some(([url]) => /\/device-(groups|tags)$/.test(url))).toBe(false)
  })

  it.each(['routeros', 'snmp'])('scopes %s assignment changes to this device and refreshes it', async (provider) => {
    supportSelectScrolling()
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: null })
    const remove = vi.spyOn(api, 'delete').mockResolvedValue({ data: null })
    const { queryClient } = open(provider, { view: 'details', role: 'operator', assigned: true })
    const refresh = vi.spyOn(queryClient, 'invalidateQueries')
    for (const [kind, prompt, option, title] of [
      ['groups', 'Add to group...', 'North branch', 'Remove from group'],
      ['tags', 'Add tag...', 'Outdoor', 'Remove tag'],
    ]) {
      const add = await screen.findByText(prompt)
      add.closest('button')!.focus()
      await userEvent.keyboard('{ArrowDown}')
      const choice = await screen.findByRole('option', { name: option })
      await waitFor(() => expect(choice).toHaveFocus())
      expect(screen.getAllByRole('option')).toHaveLength(1)
      await userEvent.keyboard('{Enter}')
      await waitFor(() => expect(post).toHaveBeenCalledWith(`${base}/${kind}/new-${kind}`))
      await userEvent.click(screen.getByTitle(title))
      await waitFor(() => expect(remove).toHaveBeenCalledWith(`${base}/${kind}/old-${kind}`))
    }
    expect(post).toHaveBeenCalledTimes(2)
    expect(remove).toHaveBeenCalledTimes(2)
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(4))
    for (const [filters] of refresh.mock.calls) expect(filters?.queryKey).toEqual(['device', 'org', 'd1'])
  })

  it('leaves the assignment panels off the Proxmox page', async () => {
    open('proxmox', { view: 'details', assigned: true })
    expect(await screen.findByTestId('device-hostname')).toHaveTextContent('core-rtr-01')
    expect(screen.queryByText('Main branch')).toBeNull()
    expect(screen.queryByText('Indoor')).toBeNull()
    expect(screen.queryByText(/Add (to group|tag)\.\.\./)).toBeNull()
  })

  it('shows both empty states for an unassigned device', async () => {
    open('routeros', { view: 'details' })
    expect(await screen.findByText('No groups assigned')).toBeVisible()
    expect(screen.getByText('No tags assigned')).toBeVisible()
  })
})

describe('sections by kind of device, and Configure from what the server says', () => {
  it('gives a router the monitoring sections and one Configure entry', async () => {
    open('routeros')
    await connect()
    const listed = await sections()
    expect(listed).toEqual(expect.arrayContaining([...MONITOR, 'configure']))
    expect(listed.filter((id) => id === 'configure')).toHaveLength(1)
    expect(listed.filter((id) => OLD_CONFIGURE.includes(id))).toEqual([])
  })

  it.each(['snmp', 'unifi', 'unknown'])('gives a %s device the monitoring sections alone', async (provider) => {
    open(provider)
    await screen.findByRole('button', { name: 'More actions for core-rtr-01' })
    expect(await sections()).toEqual(MONITOR)
    expect(screen.queryByRole('button', { name: 'Configure' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Connect' })).toBeNull()
  })

  it('keeps the Proxmox page as it is: no sections, no Connect, no Configure', async () => {
    open('proxmox')
    expect(await screen.findByTestId('device-hostname')).toHaveTextContent('core-rtr-01')
    expect(screen.queryByRole('combobox', { name: 'Device section' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Configure' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Connect' })).toBeNull()
  })

  it('leaves out Configure when configuration is not available, and says why', async () => {
    open('routeros', { status: 'offline', answer: answerFor('routeros', { configuration: 'unavailable' }) })
    expect(await screen.findByText('Configuration is not available: The device is not online.')).toHaveAttribute('role', 'status')
    expect(await sections()).not.toContain('configure')
    expect(screen.queryByRole('button', { name: 'Configure' })).toBeNull()
  })

  it('offers a router everything when the server gives no answer', async () => {
    open('routeros', { answer: Object.assign(new Error('x'), { isAxiosError: true, response: { status: 404 } }) })
    expect(await ways()).toEqual(['WinBox', 'SSH'])
    expect(await sections()).toEqual(expect.arrayContaining([...MONITOR, 'configure']))
  })
})

describe('one Configure entry', () => {
  it('opens Configure from its one entry', async () => {
    const { go } = open('routeros')
    await userEvent.click(await screen.findByRole('button', { name: 'Configure' }))
    expect(go).toHaveBeenCalledWith(expect.objectContaining({ search: { view: 'configure' } }))
  })

  it('opens Configure on its front page, with every section the router had', async () => {
    open('routeros', { view: 'configure' })
    const all = within(await screen.findByRole('region', { name: 'Everything on this router' }))
    expect(all.getAllByRole('button')).toHaveLength(OLD_CONFIGURE.length)
    expect(CONFIGURE_SECTIONS).toEqual(expect.arrayContaining(OLD_CONFIGURE))
    expect((await chooser()).value).toBe('configure')
  })

  it('opens the configuration section the address names, and leads back to the front page', async () => {
    const { go } = open('routeros', { view: 'configure', section: 'firewall' })
    expect(await screen.findByRole('heading', { level: 2, name: 'Filter and NAT rules' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'All settings' }))
    expect(go).toHaveBeenCalledWith(expect.objectContaining({ search: { view: 'configure' } }))
  })

  it('moves to a configuration section or a common job by changing the address', async () => {
    const { go } = open('routeros', { view: 'configure' })
    await userEvent.click(await screen.findByRole('button', { name: 'DNS' }))
    expect(go).toHaveBeenLastCalledWith(expect.objectContaining({ search: { view: 'configure', section: 'dns' } }))
    await userEvent.click(screen.getByRole('button', { name: /^Set up WiFi/ }))
    expect(go).toHaveBeenLastCalledWith(expect.objectContaining({ search: { view: 'configure', section: 'setup-wifi' } }))
  })

  it('opens the same front page for a router once saved as Simple', async () => {
    open('routeros', { view: 'configure', stored: { 'tod-simple-mode': JSON.stringify({ d1: 'simple' }) } })
    expect(await screen.findByRole('region', { name: 'Common jobs' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simple' })).toBeNull()
  })
})

describe('old addresses', () => {
  it('accepts the new address and drops what it does not know', () => {
    expect(accept({ view: 'configure', section: 'firewall' })).toEqual({ view: 'configure', section: 'firewall' })
    expect(accept({ view: 'configure', section: 'setup-wifi' })).toEqual({ view: 'configure', section: 'setup-wifi' })
    expect(accept({ view: 'configure', section: 'nonsense' })).toEqual({ view: 'configure' })
    expect(accept({ view: 'configure', section: 'overview' })).toEqual({ view: 'configure' })
    expect(accept({ view: 'health', section: 'firewall' })).toEqual({ view: 'health' })
    expect(accept({ view: 'nonsense' })).toEqual({})
  })

  it.each(OLD_CONFIGURE)('sends ?view=%s on a router to that section of Configure, replacing the address', async (old) => {
    const { go } = open('routeros', { view: old })
    await waitFor(() => expect(go).toHaveBeenCalledWith({ search: { view: 'configure', section: old }, replace: true }))
  })

  it('sends ?view=setup on a router to Configure, replacing the address', async () => {
    const { go } = open('routeros', { view: 'setup' })
    await waitFor(() => expect(go).toHaveBeenCalledWith({ search: { view: 'configure' }, replace: true }))
  })

  it.each(MONITOR)('leaves ?view=%s where it is', async (view) => {
    const { go } = open('routeros', { view })
    await connect()
    expect((await chooser()).value).toBe(view)
    expect(go).not.toHaveBeenCalled()
  })

  it('does not send a device without configuration anywhere: an old configuration address opens Overview', async () => {
    const { go, waitForCapabilities } = open('snmp', { view: 'firewall' })
    expect((await chooser()).value).toBe('overview')
    await waitForCapabilities()
    expect((await chooser()).value).toBe('overview')
    expect(go).not.toHaveBeenCalled()
  })
})

describe('Connect', () => {
  it('offers WinBox in the browser and SSH, in that order', async () => {
    open('routeros')
    expect(await ways()).toEqual(['WinBox', 'SSH'])
  })

  it('remembers the way last used in the browser\'s store', async () => {
    const { store } = open('routeros')
    await connect()
    await userEvent.click(screen.getByRole('button', { name: 'Other ways to connect' }))
    await userEvent.click(screen.getByRole('menuitem', { name: /^SSH/ }))
    expect(store.setItem).toHaveBeenCalledWith('tod-connect-method', 'ssh')
  })

  it('puts the remembered way first', async () => {
    open('routeros', { stored: { 'tod-connect-method': 'ssh' } })
    expect(await ways()).toEqual(['SSH', 'WinBox'])
  })

  // The server gates all three ways alike, so its one answer decides the whole group.
  it('offers no way to connect when the answer refuses it, and keeps the remembered way in the store', async () => {
    const { store, waitForCapabilities } = open('routeros', { stored: { 'tod-connect-method': 'ssh' }, answer: answerFor('routeros', { terminal: 'denied' }) })
    await screen.findByRole('button', { name: 'Configure' })
    await waitForCapabilities()
    expect(screen.queryByRole('group', { name: 'Connect' })).toBeNull()
    expect(store.setItem).not.toHaveBeenCalled()
    expect(store.removeItem).not.toHaveBeenCalled()
  })

  it('ignores a stored way it does not know', async () => {
    open('routeros', { stored: { 'tod-connect-method': 'telnet' } })
    expect(await ways()).toEqual(['WinBox', 'SSH'])
  })

  it('offers a viewer no way to connect', async () => {
    open('routeros', { role: 'viewer' })
    await screen.findByRole('button', { name: 'Configure' })
    expect(screen.queryByRole('group', { name: 'Connect' })).toBeNull()
  })
})

describe('More', () => {
  it('holds Edit device and Delete device for an administrator', async () => {
    open('routeros')
    await userEvent.click(await screen.findByRole('button', { name: 'More actions for core-rtr-01' }))
    expect(await screen.findByRole('menuitem', { name: 'Edit device' })).toHaveAttribute('data-testid', 'button-edit-device')
    expect(screen.getByRole('menuitem', { name: 'Delete device' })).toBeInTheDocument()
  })

  it('holds Edit device alone for an operator', async () => {
    open('routeros', { role: 'operator' })
    await userEvent.click(await screen.findByRole('button', { name: 'More actions for core-rtr-01' }))
    expect(await screen.findByRole('menuitem', { name: 'Edit device' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Delete device' })).toBeNull()
  })

  it('is not shown to a viewer, who can change nothing', async () => {
    open('routeros', { role: 'viewer' })
    await screen.findByRole('button', { name: 'Configure' })
    expect(screen.queryByRole('button', { name: 'More actions for core-rtr-01' })).toBeNull()
  })
})

it('leads with name, status, model, address and version', async () => {
  open('routeros')
  expect(await screen.findByTestId('device-hostname')).toHaveTextContent('core-rtr-01')
  const head = screen.getByTestId('device-hostname').closest('div')!.parentElement!
  expect(head).toHaveTextContent('Online')
  expect(head).toHaveTextContent('CCR2004-16G-2S+')
  expect(head).toHaveTextContent('198.51.100.11')
  expect(head).toHaveTextContent('RouterOS 7.16')
})

it.each([
  ['auto', null],
  ['portal_ca', null],
  ['insecure', 'Insecure TLS'],
  ['plain', 'Plain-Text'],
])('says in words when the connection is weak (%s)', async (tls_mode, words) => {
  open('routeros', { tls_mode })
  const head = (await screen.findByTestId('device-hostname')).closest('header')!
  if (words) expect(within(head).getByText(words)).toBeVisible()
  else expect(within(head).queryByText(/TLS|Plain-Text|Verified/)).toBeNull()
})
