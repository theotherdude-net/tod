import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor } from '@/test/test-utils'
import { WirelessPage } from '../wireless/WirelessPage'
import { WirelessLinksTable } from '../wireless/WirelessLinksTable'

const calls = vi.hoisted(() => ({ get: vi.fn(), issues: vi.fn(), all: vi.fn(), links: vi.fn(), site: vi.fn(), history: vi.fn() }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  api: { get: calls.get },
  metricsApi: { wirelessIssues: calls.issues, fleetWirelessIssues: calls.all },
  wirelessApi: { getLinks: calls.links, getSiteLinks: calls.site },
  signalHistoryApi: { get: calls.history },
}))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))
vi.mock('@tanstack/react-router', async () => ({
  ...(await vi.importActual<typeof import('@tanstack/react-router')>('@tanstack/react-router')),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}))

const link = (n: number, more = {}) => ({
  id: 'l' + n, ap_device_id: 'ap', cpe_device_id: 'c' + n, ap_hostname: 'North Tower', cpe_hostname: 'House ' + n, interface: 'wlan1',
  client_mac: '00:00:5E:00:53:0' + n, signal_strength: -60, tx_ccq: 90, tx_rate: '144Mbps', rx_rate: '72Mbps', state: 'active',
  missed_polls: 0, discovered_at: '2026-01-01T00:00:00Z', last_seen: new Date().toISOString(), ...more,
})
const weak = { device_id: 'ap', hostname: 'North Tower', interface: 'wlan2', issue: 'Signal: -81 dBm', signal: -81, ccq: 40, client_count: 4, frequency: 5180 }
const broken = new AxiosError('Request failed with status code 503', undefined, undefined, undefined,
  { status: 503, data: { detail: 'Wireless is unavailable' } } as AxiosResponse)

beforeEach(() => {
  vi.clearAllMocks()
  calls.get.mockResolvedValue({ data: { native: 7, signal: -60, sites: [] } })
  calls.issues.mockResolvedValue([])
  calls.links.mockResolvedValue({ items: [link(1), link(2, { state: 'down', signal_strength: null })], total: 2 })
  calls.history.mockResolvedValue({ items: [] })
})

describe('Wireless', () => {
  it('shows an organization its clients, its weak radios and its links together', async () => {
    calls.issues.mockResolvedValue([weak])
    render(<WirelessPage tenantId="org" />)
    expect(await screen.findByText(/7 wireless clients/)).toBeVisible()
    expect(await screen.findByText('House 1')).toBeVisible()
    expect(screen.getByRole('region', { name: 'Needs attention' })).toHaveTextContent(/North Tower.*wlan2.*-81 dBm.*40%.*4 clients.*5180 MHz/)
  })

  it('says a list of weak radios may be cut', async () => {
    calls.issues.mockResolvedValue(Array.from({ length: 10 }, (_, i) => ({ ...weak, interface: 'wlan' + i })))
    render(<WirelessPage tenantId="org" />)
    expect(await screen.findByText(/10 worst/)).toBeVisible()
  })

  it('does not call radios healthy when none was measured', async () => {
    calls.get.mockResolvedValue({ data: { native: null, signal: null, sites: [{ label: 'HQ', wireless: 3, wired: 1, total: 4, aps: [] }] } })
    render(<WirelessPage tenantId="org" />)
    expect(await screen.findByText(/3 wireless clients/)).toBeVisible()
    expect(screen.queryByText(/no weak radios/i)).toBeNull()
    expect(screen.getByText(/no signal readings/i)).toBeVisible()
  })

  it('does not count clients when one site could not be read', async () => {
    calls.get.mockResolvedValue({ data: { native: 2, signal: -50, sites: [{ label: 'HQ', unavailable: true }] } })
    render(<WirelessPage tenantId="org" />)
    expect(await screen.findByText(/HQ/)).toBeVisible()
    expect(screen.queryByText(/2 wireless clients/)).toBeNull()
  })

  it('reads every organization for a super admin who has not chosen one', async () => {
    calls.all.mockResolvedValue([{ ...weak, tenant_name: 'Cedar' }])
    render(<WirelessPage tenantId={null} />)
    expect(await screen.findByText(/Cedar/)).toBeVisible()
    expect(calls.links).not.toHaveBeenCalled()
  })

  it('keeps the filter in reach and works on a site as well', async () => {
    calls.site.mockResolvedValue({ items: [link(1), link(2, { state: 'down' })], total: 2 })
    const user = userEvent.setup()
    render(<WirelessLinksTable tenantId="org" siteId="s" />)
    await user.selectOptions(await screen.findByLabelText('State'), 'down')
    expect(screen.queryByText('House 1')).toBeNull()
    expect(screen.getByText('House 2')).toBeVisible()
    await user.type(screen.getByLabelText('Find a link'), 'nowhere')
    expect(screen.getByText('No link matches.')).toBeVisible()
    await user.clear(screen.getByLabelText('Find a link'))
    await user.selectOptions(screen.getByLabelText('State'), '')
    expect(screen.getByText('House 1')).toBeVisible()
  })

  it('tells a failed read from having no links', async () => {
    calls.links.mockRejectedValue(broken)
    render(<WirelessLinksTable tenantId="org" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Wireless is unavailable')
    expect(screen.queryByText(/no wireless links/i)).toBeNull()
  })

  it('opens the signal history from the keyboard', async () => {
    const user = userEvent.setup()
    render(<WirelessLinksTable tenantId="org" />)
    const open = await screen.findByRole('button', { name: 'Signal history of House 1' })
    open.focus()
    await user.keyboard('{Enter}')
    expect(open).toHaveAttribute('aria-expanded', 'true')
    await waitFor(() => expect(calls.history).toHaveBeenCalledWith('org', 'ap', '00:00:5E:00:53:01', '7d'))
  })
})
