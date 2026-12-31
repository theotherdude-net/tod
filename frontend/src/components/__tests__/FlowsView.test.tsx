import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, within } from '@/test/test-utils'
import { FlowsView } from '@/components/monitoring/FlowsView'
import { api } from '@/lib/api'

afterEach(() => vi.restoreAllMocks())

const devices = [
  { id: 'd1', hostname: 'edge-1' },
  { id: 'd2', hostname: 'edge-2' },
]
const coverage = {
  exporter: 'd2', version: 'ipfix', rate: 10, rate_source: 'exporter', last_seen: '2026-12-24T12:00:00Z',
  first: '2026-12-24T11:00:00Z', last: '2026-12-24T11:59:00Z', total_bytes: 4096, other_bytes: 1024,
  missing_packets: 0, missing_flows: 5, awaiting_template: 0, unusable: 0, datagrams: 9, interface: null,
  compared_with_interface_counter: { ratio: null, reason: 'Interface names are not linked to flow interface numbers.' },
}
const item = (more: object) => ({ bytes: 1024, packets: 10, bytes_estimated: null, time_estimated: false, ...more })

function serve(reply: (params: Record<string, string>) => unknown) {
  return vi.spyOn(api, 'get').mockImplementation(async (_url, config) => {
    const data = reply((config?.params ?? {}) as Record<string, string>)
    if (data instanceof Error) throw data
    return { data }
  })
}
const failure = (status: number) => Object.assign(new Error('x'), { isAxiosError: true, response: { status } })

it('lists exporters apart, then one exporter with its coverage', async () => {
  const get = serve((p) =>
    !p.device_id
      ? { items: [item({ device_id: 'd2', bytes: 4096, bytes_estimated: 40960 }), item({ device_id: 'd1', bytes: 100 })], coverage: null }
      : {
          items: [
            item({ src: '198.51.100.7', bytes: 2048, bytes_estimated: 20480 }),
            item({ src: '198.51.100.8', bytes: 1024, bytes_estimated: 10240, time_estimated: true }),
          ],
          coverage,
        },
  )
  render(<FlowsView tenant="org" devices={devices} />)
  // The largest exporter is chosen first. Exporters are listed, never added together.
  const exporter = (await screen.findByLabelText('Exporter')) as HTMLSelectElement
  // An estimate and a figure as sent are not the same measure, so each says which it is.
  expect([...exporter.options].map((o) => o.textContent)).toEqual(['edge-2 · 40.0 KiB estimated', 'edge-1 · 100 B as sent'])
  const table = await screen.findByRole('table', { name: 'Top sources' })
  const rows = within(table).getAllByRole('row')
  expect(rows.map((r) => r.textContent)).toEqual([
    expect.stringMatching(/Source.*Bytes.*Estimated.*Share/),
    expect.stringMatching(/198\.51\.100\.7.*2\.0 KiB.*20\.0 KiB.*50%/),
    expect.stringMatching(/198\.51\.100\.8.*time estimated.*1\.0 KiB.*10\.0 KiB.*25%/),
  ])
  expect(screen.getByText('The Estimated column is scaled up from 1 in 10 sampling.')).toBeInTheDocument()
  // One row was placed by arrival time, and the screen says what that means.
  expect(screen.getByText('Some flows did not say when they happened; TOD used the time they arrived.')).toBeInTheDocument()
  expect(screen.getByText('Lost in this window: 5 flow records.')).toBeInTheDocument()
  expect(screen.getByText('1.0 KiB in smaller conversations is not listed.')).toBeInTheDocument()
  expect(screen.getByText('Traffic forwarded in hardware may be missing.')).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith('/api/tenants/org/flows/top', expect.objectContaining({
    params: expect.objectContaining({ device_id: 'd2', by: 'source' }),
  }))

  await userEvent.click(screen.getByRole('button', { name: 'Applications' }))
  await screen.findByRole('table', { name: 'Top applications' })
  expect(get).toHaveBeenLastCalledWith('/api/tenants/org/flows/top', expect.objectContaining({
    params: expect.objectContaining({ device_id: 'd2', by: 'application' }),
  }))
  await userEvent.selectOptions(screen.getByLabelText('Exporter'), 'd1')
  await vi.waitFor(() =>
    expect(get).toHaveBeenLastCalledWith('/api/tenants/org/flows/top', expect.objectContaining({
      params: expect.objectContaining({ device_id: 'd1', by: 'application' }),
    })),
  )
})

it('keeps conversations to a day and shows no estimate column without estimates', async () => {
  serve((p) =>
    !p.device_id
      ? { items: [item({ device_id: 'd1' })], coverage: null }
      : { items: [item({ src: '198.51.100.7', dst: '203.0.113.1', proto: 6, service_port: 443 })], coverage: { ...coverage, rate: null, rate_source: 'unsampled', missing_flows: 0, other_bytes: 0 } },
  )
  render(<FlowsView tenant="org" devices={devices} />)
  await userEvent.selectOptions(await screen.findByLabelText('Flow time range'), '168')
  await userEvent.click(screen.getByRole('button', { name: 'Conversations' }))
  const range = screen.getByLabelText('Flow time range') as HTMLSelectElement
  expect(range.value).toBe('24')
  expect([...range.options].map((o) => o.value)).toEqual(['1', '6', '24'])
  const table = await screen.findByRole('table', { name: 'Top conversations' })
  expect(within(table).queryByText('Estimated')).not.toBeInTheDocument()
  expect(within(table).getByText('198.51.100.7 → 203.0.113.1 · TCP 443')).toBeInTheDocument()
  expect(screen.getByText('The exporter reports no sampling.')).toBeInTheDocument()
  expect(screen.queryByText(/did not say when they happened/)).toBeNull()
})

it('says when nothing exports, when a device was silent, and when the server refuses', async () => {
  let mode = 'none'
  serve((p) => {
    if (mode === 'none') return { items: [], coverage: null }
    if (!p.device_id) return { items: [item({ device_id: 'd1' })], coverage: null }
    return mode === 'silent' ? { items: [], coverage: null } : failure(mode === 'slow' ? 503 : 403)
  })
  const { unmount } = render(<FlowsView tenant="org" devices={devices} />)
  expect(await screen.findByText(/No device has sent flows in this window. Assign a flow sender under Connected services/)).toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  unmount()
  for (const [next, text] of [
    ['silent', 'This device sent no flows in this window. That is different from zero traffic.'],
    ['slow', 'That took too long. Choose a shorter time range.'],
    ['denied', 'You do not have access to flows.'],
  ]) {
    mode = next
    const view = render(<FlowsView tenant="org" devices={devices} />)
    expect(await screen.findByText(text)).toBeInTheDocument()
    view.unmount()
  }
})

it('shows detail lost by TOD inside the window, and only flow loss', async () => {
  serve((p) => (!p.device_id ? { items: [item({ device_id: 'd1' })], coverage: null } : { items: [item({ src: '198.51.100.7' })], coverage }))
  const ago = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
  render(
    <FlowsView
      tenant="org"
      devices={devices}
      gaps={[
        { source: 'flow', from: ago(30), to: ago(20), dropped: 1200, reason: 'key_share' },
        { source: 'flow', from: ago(300), to: ago(290), dropped: 7, reason: 'key_table' },
        { source: 'syslog', from: ago(30), to: ago(20), dropped: 3, reason: 'rate_limit' },
      ]}
    />,
  )
  const note = (await screen.findByText(/TOD discarded flow detail in this window/)).closest('[role="status"]') as HTMLElement
  expect(within(note).getAllByRole('listitem')).toHaveLength(1)
  expect(note).toHaveTextContent(/1,200 dropped.*\(Detail dropped: this exporter reached its share of conversations\)/)
  await userEvent.selectOptions(screen.getByLabelText('Flow time range'), '6')
  await vi.waitFor(() => expect(within(screen.getByRole('status')).getAllByRole('listitem')).toHaveLength(2))
})

it('shows an exporter\'s loss only under that exporter and names the organization\'s loss', async () => {
  serve((p) => (!p.device_id ? { items: [item({ device_id: 'd1' })], coverage: null } : { items: [item({ src: '198.51.100.7' })], coverage }))
  const ago = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
  render(
    <FlowsView
      tenant="org"
      devices={devices}
      gaps={[
        { source: 'flow', from: ago(30), to: ago(20), dropped: 1200, reason: 'key_share', scope: 'exporter', device_id: 'd1' },
        { source: 'flow', from: ago(30), to: ago(20), dropped: 55, reason: 'key_share', scope: 'exporter', device_id: 'd2' },
        { source: 'flow', from: ago(30), to: ago(20), dropped: 8, reason: 'storage_limit', scope: 'organization', device_id: null },
      ]}
    />,
  )
  const note = (await screen.findByText('TOD discarded flow detail in this window.')).closest('[role="status"]') as HTMLElement
  const rows = within(note).getAllByRole('listitem')
  expect(rows).toHaveLength(2)
  expect(rows[0]).toHaveTextContent(/^1,200 dropped.*\) · from this exporter$/)
  expect(rows[1]).toHaveTextContent(/^8 dropped.*\(Removed at the storage limit\) · for the whole organization$/)
  expect(note).not.toHaveTextContent('55 dropped')
  expect(note).not.toHaveTextContent('can include this device')
})

it('opens on one interface by name and says when it could not be narrowed to it', async () => {
  let linked = true
  const get = serve((p) =>
    !p.device_id
      ? { items: [item({ device_id: 'd2' })], coverage: null }
      : {
          items: [item({ src: '198.51.100.7' })],
          coverage: linked
            ? { ...coverage, interface: { index: 2, name: 'ether1' }, compared_with_interface_counter: { ratio: 0.42, reason: null } }
            : { ...coverage, compared_with_interface_counter: { ratio: null, reason: 'This interface number was linked to its name after the window began.' } },
        },
  )
  const view = render(<FlowsView tenant="org" devices={devices} focus={{ device: 'd1', name: 'ether1' }} hours={6} />)
  expect(await screen.findByText('ether1 on edge-1')).toBeInTheDocument()
  await screen.findByRole('table', { name: 'Top sources' })
  // The device is the one asked for, not the largest exporter, and it cannot be switched here.
  expect(screen.queryByLabelText('Exporter')).toBeNull()
  expect((screen.getByLabelText('Flow time range') as HTMLSelectElement).value).toBe('6')
  expect(get).toHaveBeenLastCalledWith('/api/tenants/org/flows/top', expect.objectContaining({
    params: expect.objectContaining({ device_id: 'd1', interface_name: 'ether1', by: 'source' }),
  }))
  expect(screen.getByText('Flows account for 42% of the interface counter in this window. That is lower than the interface counter.')).toBeInTheDocument()
  expect(screen.queryByText(/Not filtered/)).toBeNull()
  // The view removes the filter itself and keeps the device. A later test covers what stays.
  await userEvent.click(screen.getByRole('button', { name: 'Show all interfaces' }))
  expect(screen.queryByText('ether1 on edge-1')).toBeNull()
  view.unmount()

  linked = false
  render(<FlowsView tenant="org" devices={devices} focus={{ device: 'd1', name: 'ether1' }} hours={1} />)
  expect(
    await screen.findByText('Not filtered to ether1: these are all flows from this device. This interface number was linked to its name after the window began.'),
  ).toBeInTheDocument()
})

it('asks for a window of exactly the chosen length, so the longest range is not refused', async () => {
  const get = serve((p) => (!p.device_id ? { items: [item({ device_id: 'd1' })], coverage: null } : { items: [item({ src: '198.51.100.7' })], coverage }))
  render(<FlowsView tenant="org" devices={devices} />)
  await userEvent.selectOptions(await screen.findByLabelText('Flow time range'), '168')
  await vi.waitFor(() => {
    const asked = get.mock.calls.map(([, config]) => config!.params as { from: string; to: string; device_id?: string })
    const last = asked.filter((p) => p.device_id).at(-1)!
    // The server refuses anything longer than seven days, and fills a missing end with its own later clock.
    expect(Date.parse(last.to) - Date.parse(last.from)).toBe(168 * 3600000)
    expect(asked.every((p) => p.to)).toBe(true)
  })
})

it('offers a retry when flows cannot be read', async () => {
  let down = true
  const get = serve((p) =>
    down ? failure(500) : !p.device_id ? { items: [item({ device_id: 'd1' })], coverage: null } : { items: [item({ src: '198.51.100.7' })], coverage },
  )
  render(<FlowsView tenant="org" devices={devices} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Flows are unavailable. Try again.')
  const before = get.mock.calls.length
  down = false
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('table', { name: 'Top sources' })).toBeInTheDocument()
  expect(get.mock.calls.length).toBeGreaterThan(before)
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
})

it('says when a list is cut, how far stored flows reach, and tells a small share from none', async () => {
  const many = Array.from({ length: 25 }, (_, n) => item({ src: '198.51.100.' + (n + 1), bytes: n ? 1 : 100000 }))
  let full = true
  const get = serve((p) =>
    !p.device_id
      ? { items: Array.from({ length: full ? 100 : 2 }, (_, n) => item({ device_id: n ? 'x' + n : 'd1' })), coverage: null }
      : { items: full ? many : many.slice(0, 2), coverage: { ...coverage, total_bytes: 100024 } },
  )
  const view = render(<FlowsView tenant="org" devices={devices} />)
  const table = await screen.findByRole('table', { name: 'Top sources' })
  expect(get).toHaveBeenCalledWith('/api/tenants/org/flows/top', expect.objectContaining({
    params: expect.objectContaining({ device_id: 'd1', limit: 25 }),
  }))
  expect(screen.getByText('The 25 largest. There may be more.')).toBeInTheDocument()
  expect(screen.getByText('The 100 largest exporters are listed. There may be more.')).toBeInTheDocument()
  expect(screen.getByText(/^Flows stored from .+ to .+\.$/)).toBeInTheDocument()
  // A row with bytes never reads as no share at all.
  expect(within(table).getAllByRole('row')[2]).toHaveTextContent('<1%')
  expect(within(table).getAllByRole('row')[1]).toHaveTextContent('100%')
  view.unmount()

  full = false
  render(<FlowsView tenant="org" devices={devices} />)
  await screen.findByRole('table', { name: 'Top sources' })
  expect(screen.queryByText(/There may be more/)).toBeNull()
})

it('groups with pressed buttons like the other switches on these screens', async () => {
  serve((p) => (!p.device_id ? { items: [item({ device_id: 'd1' })], coverage: null } : { items: [item({ src: '198.51.100.7' })], coverage }))
  render(<FlowsView tenant="org" devices={devices} />)
  const group = await screen.findByRole('group', { name: 'Group flows by' })
  expect(within(group).getAllByRole('button').map((b) => [b.textContent, b.getAttribute('aria-pressed')])).toEqual([
    ['Sources', 'true'], ['Destinations', 'false'], ['Conversations', 'false'], ['Applications', 'false'],
  ])
  expect(screen.queryByRole('tab')).toBeNull()
})

it('moves focus to what opened, and keeps the device and range when the interface filter is removed', async () => {
  const get = serve((p) =>
    !p.device_id
      ? { items: [item({ device_id: 'd2', bytes: 9000 }), item({ device_id: 'd1' })], coverage: null }
      : { items: [item({ src: '198.51.100.7' })], coverage: { ...coverage, interface: p.interface_name ? { index: 2, name: 'ether1' } : null } },
  )
  render(<FlowsView tenant="org" devices={devices} focus={{ device: 'd1', name: 'ether1' }} hours={6} />)
  expect(await screen.findByRole('heading', { name: 'ether1 on edge-1' })).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Show all interfaces' }))
  // Still edge-1 and still six hours, although edge-2 is the larger exporter.
  const exporter = (await screen.findByLabelText('Exporter')) as HTMLSelectElement
  expect(exporter.value).toBe('d1')
  expect((screen.getByLabelText('Flow time range') as HTMLSelectElement).value).toBe('6')
  expect(screen.getByLabelText('Flow time range')).toHaveFocus()
  expect(screen.queryByRole('heading', { name: 'ether1 on edge-1' })).toBeNull()
  await vi.waitFor(() => {
    const last = get.mock.calls.map(([, c]) => c!.params as Record<string, string>).filter((p) => p.device_id).at(-1)!
    expect(last.device_id).toBe('d1')
    expect(last.interface_name).toBeUndefined()
  })
})

it('says why an interface that was applied could not be compared with its counter', async () => {
  serve(() => ({
    items: [item({ src: '198.51.100.7' })],
    coverage: { ...coverage, interface: { index: 2, name: 'ether1' }, compared_with_interface_counter: { ratio: null, reason: 'The interface counter restarted in this window.' } },
  }))
  render(<FlowsView tenant="org" devices={devices} focus={{ device: 'd1', name: 'ether1' }} />)
  expect(await screen.findByText('Not compared with the interface counter: The interface counter restarted in this window.')).toBeInTheDocument()
  expect(screen.queryByText(/Not filtered/)).toBeNull()
})
