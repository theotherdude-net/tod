import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { act, render, screen, waitFor, within } from '@/test/test-utils'
import { LogsTab } from '@/components/network/LogsTab'
import { api } from '@/lib/api'

const role = vi.hoisted(() => ({ root: false }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { tenant_id: 'org' } }),
  isSuperAdmin: () => role.root,
}))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: string }) => <a href={to}>{children}</a>,
}))

const LIVE = '/api/tenants/org/devices/d1/logs'
const SOURCES = '/api/tenants/org/telemetry/sources'
const EVENTS = '/api/tenants/org/telemetry/events'
const HOUR = 3600_000
const now = Date.now()
const ago = (ms: number) => new Date(now - ms).toISOString()

const logs = {
  logs: [
    { time: 'dec/24 10:00:01', topics: 'system,info', message: 'user admin logged in' },
    { time: 'dec/24 10:00:02', topics: 'dhcp,error', message: 'pool is empty' },
  ],
  device_id: 'd1',
  count: 2,
}
const event = (id: string, more = {}) => ({
  id,
  received_at: ago(60_000),
  device_id: 'd1',
  site_id: null,
  source: 'syslog',
  match: 'bound',
  device_time: null,
  device_time_text: null,
  drift_seconds: null,
  severity: 6,
  facility: 3,
  program: 'system,info',
  message: 'message ' + id,
  truncated: false,
  attributes: {},
  source_address: '192.0.2.1',
  ...more,
})
const trap = event('t1', {
  source: 'trap',
  severity: null,
  program: null,
  message: 'linkDown',
  attributes: {
    version: 'v2c',
    trap_oid: '1.3.6.1.6.3.1.1.5.3',
    varbind_count: 3,
    varbinds: [
      ['1.3.6.1.2.1.2.2.1.8.7', 'integer', '2'],
      ['1.3.6.1.4.1.99999.1', 'hex', '00ff10'],
    ],
  },
  oid_names: { '1.3.6.1.6.3.1.1.5.3': 'linkDown', '1.3.6.1.2.1.2.2.1.8.7': 'ifOperStatus.7' },
})

type Params = Record<string, unknown>
/** Answer each endpoint, and return the parameters of every events request. */
function serve({
  enabled = true,
  gaps = [] as unknown[],
  live = async (): Promise<unknown> => logs,
  events = async (params: Params): Promise<unknown> => ({
    items: [event('a')],
    next: null,
    searched_to: ago(24 * HOUR),
    as_of: ago(0),
    asked: params,
  }),
} = {}) {
  const get = vi.spyOn(api, 'get').mockImplementation(async (url, config) => {
    if (url === SOURCES)
      return { data: { items: [], gaps, collector_enabled: enabled, collector_seen: null, as_of: ago(0) } }
    if (url === LIVE) return { data: await live() }
    if (url === EVENTS) return { data: await events(config?.params as Params) }
    throw new Error('Unexpected request ' + url)
  })
  const asked = (url: string) =>
    get.mock.calls.filter((c) => c[0] === url).map((c) => c[1]?.params as Params)
  return { asked }
}
const page = (items: unknown[], next: string | null = null) => async () => ({ items, next, searched_to: ago(24 * HOUR), as_of: ago(0) })
const full = () => [event('new'), ...Array.from({ length: 99 }, (_, n) => event('n' + n))]
const show = () => render(<LogsTab tenantId="org" deviceId="d1" active />)
const row = async (text: string | RegExp) => (await screen.findByText(text)).closest('[role="row"]') as HTMLElement

beforeEach(() => {
  // jsdom has no layout, so the virtual list needs a viewport and row heights.
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.dataset.index ? 40 : 600
  })
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(1000)
})
afterEach(() => {
  vi.restoreAllMocks()
  role.root = false
})

describe('a device with no router log to read', () => {
  const only = () => render(<LogsTab tenantId="org" deviceId="d1" active routerLog={false} />)

  it('shows stored events alone and never asks the device for its log', async () => {
    const { asked } = serve()
    only()
    expect(await screen.findByText('message a')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'On router' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Log source' })).toBeNull()
    expect(asked(LIVE)).toEqual([])
    expect(asked(SOURCES)).toEqual([{ device_id: 'd1' }])
  })

  it('says stored logs are off instead of reading the device', async () => {
    const { asked } = serve({ enabled: false })
    only()
    expect(await screen.findByText('This TOD server is not storing syslog or traps, so there is nothing to show for this device.')).toBeInTheDocument()
    expect(asked(LIVE)).toEqual([])
    expect(asked(EVENTS)).toEqual([])
  })

  it('says so when stored log status cannot be read, and does not read the device', async () => {
    const get = vi.spyOn(api, 'get').mockRejectedValue(new Error('no answer'))
    only()
    expect(await screen.findByRole('alert')).toHaveTextContent('Stored logs could not be read. Reload to try again.')
    expect(get.mock.calls.map((c) => c[0])).toEqual([SOURCES])
  })
})

describe('router logs while the collector is off', () => {
  it('shows the live read with its filters and nothing else', async () => {
    const { asked } = serve({ enabled: false })
    const user = userEvent.setup()
    show()
    expect(await screen.findByText('pool is empty')).toHaveClass('text-error')
    expect(screen.getByText('user admin logged in')).toHaveClass('text-text-primary')
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Time', 'Topics', 'Message'])
    expect(screen.getByText('Showing 2 entries')).toBeInTheDocument()
    expect(asked(LIVE)).toEqual([{ limit: 100, topic: undefined, search: undefined }])
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Auto'])
    const [topic, limit] = screen.getAllByRole('combobox')
    expect(screen.getAllByRole('combobox')).toHaveLength(2)

    await user.selectOptions(topic, 'dhcp')
    await user.selectOptions(limit, '200')
    await user.type(screen.getByPlaceholderText('Search logs...'), 'p')
    await waitFor(() => expect(asked(LIVE).at(-1)).toEqual({ limit: 200, topic: 'dhcp', search: 'p' }))
    await user.click(screen.getByRole('button', { name: 'Auto' }))
    expect(screen.getByTitle('Auto-refresh on (10s)')).toBeInTheDocument()
    expect(await screen.findByText(/auto-refreshing every 10s/)).toBeInTheDocument()
    expect(asked(EVENTS)).toEqual([])
  })

  it('names the live read controls and says whether auto-refresh is on', async () => {
    serve({ enabled: false })
    const user = userEvent.setup()
    show()
    await screen.findByText('pool is empty')
    expect(screen.getByRole('textbox', { name: 'Search router log' })).toBe(screen.getByPlaceholderText('Search logs...'))
    expect(screen.getByRole('combobox', { name: 'Topic' })).toHaveValue('')
    expect(screen.getByRole('combobox', { name: 'Entries to read' })).toHaveValue('100')
    const auto = screen.getByRole('button', { name: 'Auto' })
    expect(auto).toHaveAttribute('aria-pressed', 'false')
    expect(auto).toHaveAccessibleDescription('Auto-refresh off')
    await user.click(auto)
    expect(auto).toHaveAttribute('aria-pressed', 'true')
    for (const heading of screen.getAllByRole('columnheader')) expect(heading).toHaveAttribute('scope', 'col')
  })

  it('tells an empty log from an unreachable device', async () => {
    serve({ enabled: false, live: async () => ({ logs: [], device_id: 'd1', count: 0 }) })
    const { unmount } = show()
    expect(await screen.findByText('Device returned no logs.')).toBeInTheDocument()
    unmount()
    vi.mocked(api.get).mockRejectedValue(new Error('offline'))
    show()
    expect(await screen.findByText(/Failed to fetch device logs/)).toBeInTheDocument()
  })
})

describe('stored logs', () => {
  it('opens on stored events for this device and reads the router only on request', async () => {
    const { asked } = serve()
    const user = userEvent.setup()
    show()
    expect(await screen.findByText('message a')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stored' })).toHaveAttribute('aria-pressed', 'true')
    const [first] = asked(EVENTS)
    expect(first).toMatchObject({ device_id: 'd1', limit: 100 })
    expect(Math.abs(Date.now() - 24 * HOUR - Date.parse(first.from as string))).toBeLessThan(60_000)
    expect(asked(LIVE)).toEqual([])

    await user.click(screen.getByRole('button', { name: 'On router' }))
    expect(await screen.findByText('pool is empty')).toBeInTheDocument()
    expect(screen.queryByText('message a')).toBeNull()
    expect(asked(SOURCES)).toHaveLength(1)
  })

  it('shows device time as a time, as sent, or as not sent', async () => {
    serve({
      events: page([
        // Received at a fixed time with no :07 in it, so only the device time can match below.
        event('a', { received_at: '2026-12-24T10:30:15Z', device_time: '2026-12-24T10:00:07Z', device_time_text: '2026-12-24T10:00:07Z' }),
        event('b', { device_time_text: 'Dec 24 10:00:08' }),
        event('c', { program: null }),
      ]),
    })
    show()
    expect(within(await row('message a')).getByText(/Dec 24, 2026.*:07/)).toBeInTheDocument()
    expect(within(await row('message b')).getByText('Dec 24 10:00:08')).toBeInTheDocument()
    expect(within(await row('message c')).getByText('not sent')).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Received', 'Device time', 'Severity', 'Program', 'Message',
    ])
  })

  it('names every severity in words and leaves a missing one blank', async () => {
    const words = ['emergency', 'alert', 'critical', 'error', 'warning', 'notice', 'info', 'debug']
    serve({
      events: page([...words.map((w, n) => event(w, { severity: n })), event('none', { severity: null })]),
    })
    show()
    for (const w of words) expect(within(await row('message ' + w)).getAllByRole('cell')[2]).toHaveTextContent(w)
    expect(within(await row('message none')).getAllByRole('cell')[2]).toHaveTextContent('—')
  })

  it('flags a device clock a minute or more away from receipt', async () => {
    const sent = { device_time: ago(0) }
    serve({
      events: page([
        event('near', { ...sent, drift_seconds: -59 }),
        event('minute', { ...sent, drift_seconds: 60 }),
        event('hours', { ...sent, drift_seconds: -7300 }),
        event('year', { ...sent, drift_seconds: -366 * 86400 }),
      ]),
    })
    show()
    expect(within(await row('message near')).queryByText(/device clock/)).toBeNull()
    expect(within(await row('message minute')).getByText('device clock 1 min ahead')).toBeInTheDocument()
    expect(within(await row('message hours')).getByText('device clock 2 h behind')).toBeInTheDocument()
    expect(within(await row('message year')).getByText('device clock 1 y behind')).toBeInTheDocument()
  })

  it('asks for this device\'s loss and says whose each loss is', async () => {
    const { asked } = serve({
      gaps: [
        { source: 'syslog', from: ago(2 * HOUR), to: ago(HOUR), dropped: 37, reason: 'rate_limit', scope: 'exporter', device_id: 'd1' },
        { source: 'syslog', from: ago(2 * HOUR), to: ago(HOUR), dropped: 9, reason: 'rate_limit', scope: 'exporter', device_id: 'd2' },
        { source: 'trap', from: ago(3 * HOUR), to: ago(HOUR), dropped: 4, reason: 'storage_limit', scope: 'organization', device_id: null },
      ],
    })
    show()
    const banner = (await screen.findByText('Events may be missing.')).closest('[role="status"]') as HTMLElement
    expect(asked(SOURCES)).toEqual([{ device_id: 'd1' }])
    const rows = within(banner).getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent(/^Syslog: 37 events dropped.*\(This sender went over its rate limit\) · from this device$/)
    expect(rows[1]).toHaveTextContent(/^SNMP traps: 4 events dropped.*\(Removed at the storage limit\) · for the whole organization$/)
    expect(banner).not.toHaveTextContent('9 events')
    expect(banner).not.toHaveTextContent('including this device')
  })

  it('warns about gaps inside the shown range only, with or without a count', async () => {
    serve({
      gaps: [
        { source: 'syslog', from: ago(2 * HOUR), to: ago(HOUR), dropped: 1200, reason: 'stale' },
        { source: 'trap', from: ago(3 * HOUR), to: null, dropped: null, reason: 'invalid' },
        { source: 'syslog', from: ago(50 * HOUR), to: ago(49 * HOUR), dropped: 7, reason: 'stale' },
        // Lost flow detail is not a missing log event.
        { source: 'flow', from: ago(2 * HOUR), to: ago(HOUR), dropped: 5, reason: 'key_share' },
      ],
    })
    const user = userEvent.setup()
    show()
    const banner = (await screen.findByText(/Events may be missing/)).closest('[role="status"]') as HTMLElement
    expect(within(banner).getAllByRole('listitem')).toHaveLength(2)
    expect(banner).toHaveTextContent(/Syslog: 1,200 events dropped.*\(Arrived after the assignment changed\)/)
    expect(banner).toHaveTextContent(/SNMP traps: unknown number of events dropped.*\(Could not be read\)/)

    await user.selectOptions(screen.getByLabelText('Source'), 'trap')
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(1))
    await user.selectOptions(screen.getByLabelText('Source'), 'syslog')
    await user.selectOptions(screen.getByLabelText('Time range'), 'Last hour')
    await screen.findByText('message a')
    // Gap ends an hour before the fixture time, just outside a range that starts later.
    expect(screen.queryByText(/Events may be missing/)).toBeNull()
  })

  it('expands a trap to its OID and variables', async () => {
    serve({ events: page([trap, event('a', { truncated: true })]) })
    const user = userEvent.setup()
    show()
    const open = await screen.findByRole('button', { name: 'Trap variables (3)' })
    expect(open).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getAllByRole('button', { name: /Trap variables/ })).toHaveLength(1)
    open.focus()
    await user.keyboard('{Enter}')
    expect(open).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('1.3.6.1.6.3.1.1.5.3').closest('p')).toHaveTextContent('Trap OID 1.3.6.1.6.3.1.1.5.3 · linkDown')
    const table = screen.getByRole('table', { name: 'Trap variables' })
    const cells = within(table).getAllByRole('row').map((r) => [...r.children].map((c) => c.textContent))
    expect(cells).toEqual([
      ['OID', 'Name', 'Type', 'Value'],
      ['1.3.6.1.2.1.2.2.1.8.7', 'ifOperStatus.7', 'integer', '2'],
      ['1.3.6.1.4.1.99999.1', '—', 'hex', '00ff10'],
    ])
    expect(within(table).getByText('00ff10')).toHaveClass('font-mono')
    expect(screen.getByText('2 of 3 variables stored.')).toBeInTheDocument()
    expect(within(await row('message a')).getByText('truncated')).toBeInTheDocument()
  })

  it('links only super admins to unmatched senders', async () => {
    serve()
    const { unmount } = show()
    await screen.findByText('message a')
    expect(screen.queryByRole('link')).toBeNull()
    unmount()
    role.root = true
    show()
    expect(await screen.findByRole('link', { name: 'Unmatched senders' })).toHaveAttribute('href', '/integrations')
  })

  it('sends filters as typed, and text only from 2 to 80 characters', async () => {
    const { asked } = serve()
    const user = userEvent.setup()
    show()
    await screen.findByText('message a')
    const search = screen.getByLabelText('Search messages')
    expect(search).toHaveAttribute('maxlength', '80')
    await user.type(search, '%')
    expect(await screen.findByText('Enter at least 2 characters to search.')).toBeInTheDocument()
    // Let the debounce fire before checking that a short search made no request.
    await act(() => new Promise<void>((done) => setTimeout(done, 400)))
    expect(asked(EVENTS)).toHaveLength(1)
    await user.type(search, '_a')
    await waitFor(() => expect(asked(EVENTS).at(-1)).toMatchObject({ text: '%_a' }))
    // One request after the pause, not one per key.
    expect(asked(EVENTS)).toHaveLength(2)
    expect(screen.queryByText('Enter at least 2 characters to search.')).toBeNull()

    await user.selectOptions(screen.getByLabelText('Minimum severity'), '3')
    await user.selectOptions(screen.getByLabelText('Source'), 'syslog')
    await waitFor(() =>
      expect(asked(EVENTS).at(-1)).toMatchObject({ text: '%_a', severity_max: 3, source: 'syslog' }),
    )
    expect(screen.getByText('Events without a severity are hidden.')).toBeInTheDocument()
  })

  it('loads older events from the cursor and keeps the same start', async () => {
    const { asked } = serve({
      events: async ({ cursor }) => ({
        items: cursor ? [event('old')] : full(),
        next: cursor ? null : '17.abc',
        searched_to: ago(24 * HOUR),
        as_of: ago(0),
      }),
    })
    const user = userEvent.setup()
    show()
    await user.click(await screen.findByRole('button', { name: 'Load older' }))
    expect(await screen.findByText(/^101 loaded/)).toBeInTheDocument()
    expect(screen.getByText('message new')).toBeInTheDocument()
    expect(screen.queryByText(/Searched back to/)).toBeNull()
    const [first, second] = asked(EVENTS)
    expect(second).toMatchObject({ cursor: '17.abc', from: first.from, device_id: 'd1' })
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })

  it('renders a bounded number of rows', async () => {
    serve({ events: page(Array.from({ length: 200 }, (_, n) => event('n' + n))) })
    show()
    await screen.findByText('message n0')
    expect(screen.getAllByRole('row').length).toBeLessThan(60)
    expect(screen.queryByText('message n199')).toBeNull()
    expect(screen.getByRole('table')).toHaveAttribute('aria-rowcount', '201')
  })

  it.each([
    [503, 'The search took too long.', /took too long\. Narrow the time range/],
    [403, 'x', /do not have access/],
    [500, 'x', /Stored events are unavailable/],
  ])('explains a %i once, without retrying by itself', async (status, detail, message) => {
    const { asked } = serve({
      events: () => Promise.reject({ isAxiosError: true, response: { status, data: { detail } } }),
    })
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(asked(EVENTS)).toHaveLength(1)
    expect(screen.queryByText(/No stored events/)).toBeNull()
  })

  it('keeps loaded events when loading older ones fails', async () => {
    serve({
      events: async ({ cursor }) => {
        if (cursor) throw { isAxiosError: true, response: { status: 503 } }
        return { items: full(), next: '17.abc', searched_to: ago(HOUR), as_of: ago(0) }
      },
    })
    const user = userEvent.setup()
    show()
    await user.click(await screen.findByRole('button', { name: 'Load older' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Narrow the time range')
    expect(screen.getByText('message new')).toBeInTheDocument()
  })

  it('says nothing matched only when the whole range was searched', async () => {
    serve({ events: page([]) })
    show()
    expect(await screen.findByText('No stored events match in this range.')).toBeInTheDocument()
    expect(screen.queryByText(/Searched back to/)).toBeNull()
    expect(screen.queryByRole('button', { name: /older/ })).toBeNull()
  })

  it('says how far a partial search reached and goes further only when asked', async () => {
    const pages: Record<string, unknown> = {
      first: { items: [], next: '3.a', searched_to: '2026-12-24T14:05:00Z' },
      '3.a': { items: [event('a')], next: '2.a', searched_to: '2026-12-24T13:06:00Z' },
      '2.a': { items: [], next: null, searched_to: '2026-12-23T15:00:00Z' },
    }
    const { asked } = serve({
      events: async ({ cursor }) => ({ ...(pages[(cursor as string) ?? 'first'] as object), as_of: ago(0) }),
    })
    const user = userEvent.setup()
    show()
    expect(await screen.findByText(/^Searched back to .*:05:00\. No matches so far\.$/)).toBeInTheDocument()
    expect(screen.queryByText(/No stored events/)).toBeNull()
    await new Promise((done) => setTimeout(done, 100))
    expect(asked(EVENTS)).toHaveLength(1)

    await user.click(screen.getByRole('button', { name: 'Search older' }))
    expect(await screen.findByText('message a')).toBeInTheDocument()
    expect(screen.getByText(/^Searched back to .*:06:00\. No more matches so far\.$/)).toBeInTheDocument()
    expect(asked(EVENTS).at(-1)).toMatchObject({ cursor: '3.a' })

    await user.click(screen.getByRole('button', { name: 'Search older' }))
    await waitFor(() => expect(screen.queryByText(/Searched back to/)).toBeNull())
    expect(asked(EVENTS)).toHaveLength(3)
    expect(screen.getByText('message a')).toBeInTheDocument()
    expect(screen.queryByText(/No stored events/)).toBeNull()
    expect(screen.queryByRole('button', { name: /older/ })).toBeNull()
  })

  it('shows stored markup as text', async () => {
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b>'
    serve({ events: page([event('a', { message: hostile, program: '<i>p</i>', device_time_text: '<u>t</u>' })]) })
    const { container } = show()
    expect(await screen.findByText(hostile)).toBeInTheDocument()
    expect(screen.getByText('<i>p</i>')).toBeInTheDocument()
    expect(container.querySelector('img, b, i, u')).toBeNull()
  })
})
