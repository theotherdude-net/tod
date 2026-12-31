import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { IntegrationPreview } from '@/components/fleet/IntegrationPreview'
import { api } from '@/lib/api'
import providers from '../../../../backend/tests/fixtures/providers.json'

vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: async () => true }))
afterEach(() => vi.restoreAllMocks())

const sources = [{ id: 'north', label: 'North tower', provider: 'unifi' }]
const page = {
  total: 2,
  next_offset: 1,
  devices: [
    {
      identity: { source_id: 'ap' },
      name: 'North AP',
      status: 'online',
      address: '192.0.2.8',
      capabilities: ['inventory', 'latest_metrics'],
    },
  ],
  candidates: { '192.0.2.8': [{ name: 'Existing AP', identity: { provider: 'snmp' } }] },
}

describe('Integration preview', () => {
  it('only enables expansion for rows advertising latest metrics', async () => {
    const user = userEvent.setup()
    const devices = providers.map((row) => ({
      ...page.devices[0],
      name: `Fixture ${row.platform}`,
      identity: { source_id: row.provider, provider: row.provider },
      capabilities: row.capabilities,
    }))
    const get = vi.spyOn(api, 'get')
      .mockResolvedValueOnce({ data: sources })
      .mockResolvedValueOnce({ data: { devices, candidates: {}, total: devices.length, next_offset: null } })
    render(<IntegrationPreview tenantId="org" />)
    await user.click(screen.getByRole('button', { name: 'Connected services' }))
    await user.selectOptions(await screen.findByRole('combobox'), 'north')
    for (const row of providers) {
      const button = (await screen.findByText(`Fixture ${row.platform}`)).closest('button')
      expect(button?.disabled).toBe(!row.capabilities.includes('latest_metrics'))
    }
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('only requests inventory on selection and statistics on expansion', async () => {
    const user = userEvent.setup()
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ data: sources })
      .mockResolvedValueOnce({ data: page })
      .mockResolvedValueOnce({
        data: { cpu_percent: 0, memory_percent: null, rx_bps: 0, tx_bps: null, uptime_seconds: 0 },
      })
      .mockResolvedValueOnce({
        data: { ...page, next_offset: null, devices: [{ ...page.devices[0], name: 'Second AP' }] },
      })
    render(<IntegrationPreview tenantId="org" />)
    expect(get).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Connected services' }))
    await user.selectOptions(await screen.findByRole('combobox'), 'north')
    expect(await screen.findByText(/Same IP in TOD/)).toHaveTextContent('Existing AP (snmp)')
    expect(get).toHaveBeenCalledTimes(2)
    await user.click(screen.getByText('North AP'))
    expect(await screen.findByText('0%')).toBeInTheDocument()
    expect(screen.getByText('0 bps')).toBeInTheDocument()
    expect(screen.getByText('Memory').nextSibling).toHaveTextContent('—')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Second AP')).toBeInTheDocument()
    expect(screen.queryByText('Memory')).not.toBeInTheDocument()
    expect(get.mock.calls.map((c) => c[0])).toEqual([
      '/api/tenants/org/integrations',
      '/api/tenants/org/integrations/north/inventory?limit=25&offset=0',
      '/api/tenants/org/integrations/north/devices/ap/latest',
      '/api/tenants/org/integrations/north/inventory?limit=25&offset=1',
    ])
  })
  it('shows a recoverable error and the empty setup state', async () => {
    const user = userEvent.setup()
    vi.spyOn(api, 'get')
      .mockRejectedValueOnce(new Error('internal'))
      .mockResolvedValueOnce({ data: [] })
    render(<IntegrationPreview tenantId="org" />)
    await user.click(screen.getByRole('button', { name: 'Connected services' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/No UniFi sites/)).toBeInTheDocument()
  })
})

it('shows stale service observations without interpreting output as markup', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data: [] })
    .mockResolvedValueOnce({
      data: [
        {
          id: 'a',
          label: 'West',
          checks: [
            {
              name: 'dns',
              stale: true,
              last: {
                observed_at: '2026-12-19T00:00:00Z',
                payload: { state: 'OK', output: '<b>pass</b>', perfdata: 'time=0s' },
              },
            },
          ],
        },
      ],
    })
  render(<IntegrationPreview tenantId="org" />)
  await user.click(screen.getByRole('button', { name: 'Connected services' }))
  await user.click(await screen.findByRole('button', { name: 'Remote checks' }))
  expect(await screen.findByText('Stale')).toBeInTheDocument()
  expect(screen.getByText(/<b>pass/)).toBeInTheDocument()
  expect(screen.getByText('time=0s')).toBeInTheDocument()
})

it('keeps the last snapshot on a failed sync and shows live clients separately', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data: sources })
    .mockResolvedValueOnce({ data: page })
    .mockResolvedValueOnce({
      data: {
        enabled: true,
        synced: '2026-12-19T00:00:00Z',
        health: { payload: { error: 'Sync timed out' } },
        devices: [{ ...page.devices[0], gaps: [], parent: null }],
      },
    })
    .mockResolvedValueOnce({
      data: {
        totalCount: 2,
        data: [{ id: '1', type: 'WIRELESS', name: 'Workshop' }, { id: null, type: 'TELEPORT' }],
      },
    })
  render(<IntegrationPreview tenantId="org" />)
  await user.click(screen.getByRole('button', { name: 'Connected services' }))
  await user.selectOptions(await screen.findByRole('combobox'), 'north')
  await user.click(await screen.findByRole('button', { name: 'Monitoring' }))
  expect(await screen.findByText(/Stale snapshot/)).toBeInTheDocument()
  expect(screen.getByText('North AP')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Clients' }))
  expect(await screen.findByText(/Workshop/)).toBeInTheDocument()
  expect(screen.getByText(/VPN session · TELEPORT/)).toBeInTheDocument()
})

it('plots zero traffic and omits unavailable metrics on a linked AP', async () => {
  const user = userEvent.setup()
  const observed_at = new Date().toISOString()
  const ap = {
    ...page.devices[0],
    parent: 'router',
    gaps: [],
    sample: { cpu_percent: 0, memory_percent: 55, rx_bps: 0, tx_bps: null },
  }
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data: sources })
    .mockResolvedValueOnce({ data: page })
    .mockResolvedValueOnce({
      data: {
        enabled: true,
        synced: observed_at,
        devices: [ap, { ...ap, identity: { source_id: 'router' }, name: 'Gateway', parent: null }],
      },
    })
    .mockResolvedValueOnce({ data: [{ observed_at, payload: ap }] })
  render(<IntegrationPreview tenantId="org" />)
  await user.click(screen.getByRole('button', { name: 'Connected services' }))
  await user.selectOptions(await screen.findByRole('combobox'), 'north')
  await user.click(await screen.findByRole('button', { name: 'Monitoring' }))
  expect(await screen.findByText('Gateway → North AP')).toBeInTheDocument()
  await user.click(screen.getByText('North AP'))
  expect(
    (await screen.findByRole('img', { name: 'Uplink traffic rates' })).querySelectorAll('circle'),
  ).toHaveLength(1)
  expect(screen.getByText(/TX unavailable/)).toBeInTheDocument()
  expect(
    screen.getByRole('img', { name: 'CPU and memory percentages' }).querySelectorAll('circle'),
  ).toHaveLength(2)
})

it('only adds explicitly selected controller devices and links to the device page', async () => {
  const { Inventory } = await import('@/components/fleet/IntegrationPreview')
  const user = userEvent.setup()
  const data = { ...page, total: 1, next_offset: null, candidates: {} }
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data })
    .mockResolvedValue({ data: { ...data, linked: { ap: 'new-id' } } })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { linked: { ap: 'new-id' } } })
  render(<Inventory base="/api/tenants/org/integrations/site" managed onPorts={vi.fn()} />)
  expect(await screen.findByText('Add to Devices (0)')).toBeDisabled()
  await user.click(screen.getByLabelText('Monitor North AP'))
  await user.click(screen.getByText('Add to Devices (1)'))
  expect(post.mock.calls[0].slice(0, 2)).toEqual([
    '/api/tenants/org/integrations/site/link',
    { source_ids: ['ap'] },
  ])
  expect(await screen.findByRole('link', { name: 'Open device' })).toHaveAttribute(
    'href',
    '/tenants/org/devices/new-id',
  )
})

it('opens the selected UniFi site directly without fetching any other inventory', async () => {
  const user = userEvent.setup()
  const get = vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data: sources })
    .mockResolvedValueOnce({ data: page })
  render(<IntegrationPreview tenantId="org" mode="site" siteId="north" label="Manage site" />)
  expect(get).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Manage site' }))
  expect(await screen.findByText('North AP')).toBeVisible()
  expect(screen.queryByRole('combobox')).toBeNull()
  expect(get.mock.calls.map(([url]) => url)).toEqual([
    '/api/tenants/org/integrations',
    '/api/tenants/org/integrations/north/inventory?limit=25&offset=0',
  ])
})

it('gives the reason a site was not disconnected', async () => {
  const { useAuth } = await import('@/lib/auth')
  const { AxiosError } = await import('axios')
  onTestFinished(() => useAuth.setState(useAuth.getInitialState()))
  useAuth.setState({ user: { role: 'super_admin' } as never })
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.endsWith('/integrations') ? [{ ...sources[0], managed: true, local: true }] : page }))
  vi.spyOn(api, 'delete').mockRejectedValue(new AxiosError('Request failed', undefined, undefined, undefined,
    { status: 404, data: { detail: 'Site not found.' } } as never))
  const user = userEvent.setup()
  render(<IntegrationPreview tenantId="org" mode="site" siteId="north" label="Manage site" />)
  await user.click(screen.getByRole('button', { name: 'Manage site' }))
  await user.click(await screen.findByText('Connection settings'))
  await user.click(screen.getByRole('button', { name: 'Disconnect site' }))
  expect(await screen.findByText('Site not found.')).toHaveAttribute('role', 'alert')
})
