import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'
import { VerifyConnectivityStep } from '@/components/setup/VerifyConnectivityStep'
import { CONNECTION_REASONS } from '@/components/fleet/connectionReasons'
import { Route as AddRoute } from '@/routes/_authenticated/tenants/$tenantId/devices/add'
import { useAuth } from '@/lib/auth'
import { formatDateTime } from '@/lib/utils'

const calls = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  test: vi.fn(),
  remove: vi.fn(),
  scan: vi.fn(),
  bulkAdd: vi.fn(),
  confirm: vi.fn(),
  search: {} as { device?: string },
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: {
      ...actual.devicesApi,
      create: calls.create,
      get: calls.get,
      testConnection: calls.test,
      delete: calls.remove,
      scan: calls.scan,
      bulkAdd: calls.bulkAdd,
    },
    tenantsApi: { ...actual.tenantsApi, get: vi.fn().mockResolvedValue({ id: 'org-1', name: 'Example Networks' }) },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: {
      ...actual.credentialProfilesApi,
      list: vi.fn().mockResolvedValue([{ id: 'cp-snmp', name: 'Switches', credential_type: 'snmp_v2c' }]),
    },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: calls.confirm }))
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (options: object) => ({
    options,
    useParams: () => ({ tenantId: 'org-1' }),
    useSearch: () => calls.search,
  }),
  useNavigate: () => vi.fn(),
  Link: ({ to, search, children }: { to: string; search?: Record<string, string>; children: React.ReactNode }) => (
    <a href={to + (search ? '?' + new URLSearchParams(search).toString() : '')}>{children}</a>
  ),
}))

const POLLED = '2026-12-24T20:15:00Z'
const router = (over: object = {}) => ({
  id: 'device-1', hostname: 'edge-1', ip_address: '192.0.2.1', device_type: 'routeros',
  status: 'unknown', last_seen: null, ...over,
})
const switch1 = (over: object = {}) => router({ hostname: 'switch-1', ip_address: '192.0.2.10', device_type: 'snmp', ...over })
const probe = (reason: string, over: object = {}) => ({
  ok: reason === 'ok', stage: reason === 'ok' ? 'done' : 'login', reason,
  message: 'Message from the server about ' + reason + '.', probe_available: reason !== 'probe_unavailable',
  tls_mode: 'auto', elapsed_ms: 12, checked_at: POLLED, ...over,
})
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
const signIn = (role: string) =>
  useAuth.setState({
    user: { id: 'u', email: 'person@example.com', name: 'Person', role, tenant_id: 'org-1', auth_version: 1 },
    isAuthenticated: true,
    isLoading: false,
  })

async function step(props: Partial<React.ComponentProps<typeof VerifyConnectivityStep>> = {}) {
  const onComplete = vi.fn()
  const onRemoved = vi.fn()
  const view = render(
    <VerifyConnectivityStep tenantId="org-1" deviceId="device-1" onComplete={onComplete} onRemoved={onRemoved} {...props} />,
  )
  await pass(0)
  return { ...view, onComplete, onRemoved }
}
const firstPoll = () => screen.getByRole('status')

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  Object.values(calls).forEach((call) => typeof call === 'function' && call.mockReset())
  calls.search = {}
  calls.get.mockResolvedValue(router())
  calls.test.mockResolvedValue(probe('ok'))
  signIn('operator')
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  useAuth.setState(useAuth.getInitialState())
})

describe('the words for a connection test', () => {
  const REASONS = [
    'ok', 'unreachable', 'timeout', 'tls_cipher_mismatch', 'tls_cert_untrusted', 'tls_cert_changed',
    'tls_error', 'auth_failed', 'protocol_error', 'unknown', 'probe_unavailable',
  ]

  it('has its own words and its own next step for each of the eleven reasons', () => {
    expect(Object.keys(CONNECTION_REASONS).sort()).toEqual([...REASONS].sort())
    for (const part of ['words', 'next'] as const) {
      const said = REASONS.map((r) => CONNECTION_REASONS[r][part])
      said.forEach((text) => expect(text).toMatch(/^[A-Z].{15,}\.$/))
      expect(new Set(said).size).toBe(REASONS.length)
    }
  })

  it.each(REASONS)('%s: shows the stage reached, the reason in words, the message and what to do', async (reason) => {
    calls.test.mockResolvedValue(probe(reason))
    await step()
    const test = screen.getByRole('group', { name: 'Connection test' })
    expect(within(test).getByText(reason === 'ok' ? 'Stage reached: finished' : 'Stage reached: login')).toBeInTheDocument()
    expect(within(test).getByText(CONNECTION_REASONS[reason].words)).toBeInTheDocument()
    expect(within(test).getByText('Message from the server about ' + reason + '.')).toBeInTheDocument()
    expect(within(test).getByText(CONNECTION_REASONS[reason].next)).toBeInTheDocument()
  })

  it('falls back to the message from the server for a reason it does not know', async () => {
    calls.test.mockResolvedValue(probe('something_new', { stage: 'tls' }))
    await step()
    const test = screen.getByRole('group', { name: 'Connection test' })
    expect(within(test).getByText('Stage reached: TLS handshake')).toBeInTheDocument()
    expect(within(test).getByText('Message from the server about something_new.')).toBeInTheDocument()
    expect(test).not.toHaveTextContent('undefined')
    expect(test).not.toHaveTextContent('What to check')
  })

  it('says the test could not be run, with what the server answered, when the request fails', async () => {
    calls.test.mockRejectedValue({ response: { status: 429, data: { detail: 'Rate limit exceeded: 30 per 1 minute' } } })
    await step()
    const test = screen.getByRole('group', { name: 'Connection test' })
    expect(test).toHaveTextContent('The connection test could not be run.')
    expect(test).toHaveTextContent('Rate limit exceeded: 30 per 1 minute')
  })
})

describe('a RouterOS device after it is saved', () => {
  it('runs the connection test once and never by itself again', async () => {
    await step()
    expect(calls.test).toHaveBeenCalledTimes(1)
    expect(calls.test).toHaveBeenCalledWith('org-1', 'device-1')
    await pass(30_000)
    expect(calls.test).toHaveBeenCalledTimes(1)
  })

  it('says the device is saved, by name and address', async () => {
    await step()
    expect(screen.getByRole('heading', { name: 'edge-1 · 192.0.2.1' })).toBeInTheDocument()
    expect(screen.getByText('Saved. TOD keeps trying to poll it whatever this page shows.')).toBeInTheDocument()
  })

  it('waits, asking for the device every two seconds', async () => {
    await step()
    expect(firstPoll()).toHaveTextContent('Waiting for the first successful poll. This usually takes one to two minutes.')
    const asked = calls.get.mock.calls.length
    await pass(4000)
    expect(calls.get).toHaveBeenCalledTimes(asked + 2)
  })

  it('does not count a device that is online only from the handshake made when it was added', async () => {
    calls.get.mockResolvedValue(router({ status: 'online', last_seen: null }))
    await step()
    await pass(6000)
    expect(firstPoll()).toHaveTextContent('Connected when added. Waiting for the first poll.')
    expect(firstPoll()).not.toHaveTextContent('First successful poll at')
  })

  it('does not count a poll the poller reported as failed: offline with a time of last contact', async () => {
    calls.get.mockResolvedValue(router({ status: 'offline', last_seen: POLLED }))
    await step()
    await pass(6000)
    expect(firstPoll()).toHaveTextContent('Waiting for the first successful poll.')
    expect(firstPoll()).not.toHaveTextContent('First successful poll at')
    expect(firstPoll()).not.toHaveTextContent('Connected when added')
    expect(screen.queryByRole('link', { name: /Overview/ })).not.toBeInTheDocument()
  })

  it('shows the time of the first successful poll and a link to the device on Overview, then asks no more', async () => {
    await step()
    calls.get.mockResolvedValue(router({ status: 'online', last_seen: POLLED }))
    await pass(2000)
    expect(firstPoll()).toHaveTextContent('First successful poll at ' + formatDateTime(POLLED))
    expect(screen.getByRole('link', { name: 'Open edge-1 on Overview' })).toHaveAttribute('href', '/?device=device-1')
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
    expect(screen.queryByRole('button', { name: 'Finish later' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument()
  })

  it('after two minutes shows the last test result, what the poller reported, and both actions', async () => {
    calls.test.mockResolvedValue(probe('auth_failed'))
    calls.get.mockResolvedValue(router({ status: 'offline', last_seen: POLLED }))
    await step()
    await pass(120_000)
    expect(firstPoll()).toHaveTextContent('No successful poll after two minutes of waiting.')
    expect(firstPoll()).toHaveTextContent(
      'The poller reports the device offline. Time of last contact on record: ' + formatDateTime(POLLED) + '.',
    )
    expect(screen.getByText(CONNECTION_REASONS.auth_failed.words)).toBeInTheDocument()
    expect(screen.getByText(CONNECTION_REASONS.auth_failed.next)).toBeInTheDocument()
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)

    calls.test.mockResolvedValue(probe('ok'))
    fireEvent.click(screen.getByRole('button', { name: 'Test again' }))
    await pass(0)
    expect(calls.test).toHaveBeenCalledTimes(2)
    expect(screen.getByText(CONNECTION_REASONS.ok.words)).toBeInTheDocument()
    expect(firstPoll()).toHaveTextContent('Waiting for the first successful poll.')
    await pass(2000)
    expect(calls.get.mock.calls.length).toBeGreaterThan(asked)
  })

  it('Finish later leaves the step without removing anything', async () => {
    const { onComplete } = await step()
    fireEvent.click(screen.getByRole('button', { name: 'Finish later' }))
    expect(onComplete).toHaveBeenCalledOnce()
    expect(calls.remove).not.toHaveBeenCalled()
  })

  it('stops asking when the step is closed', async () => {
    await step()
    const asked = calls.get.mock.calls.length
    cleanup()
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
  })

  it('stops asking while the tab is hidden and waits again when it is shown', async () => {
    await step()
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    fireEvent(document, new Event('visibilitychange'))
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
    hidden.mockReturnValue(false)
    fireEvent(document, new Event('visibilitychange'))
    await pass(2000)
    expect(calls.get.mock.calls.length).toBeGreaterThan(asked)
    expect(calls.test).toHaveBeenCalledTimes(1)
    hidden.mockRestore()
  })
})

describe('what the wait says when it runs out', () => {
  it.each([
    [{ status: 'unknown', last_seen: null }, 'The poller has not reported on this device yet.'],
    // An SNMP device whose polls fail is reported offline and keeps no time.
    [{ status: 'offline', last_seen: null }, 'The poller reports the device offline.'],
    [{ status: 'online', last_seen: null }, 'The poller has not reported on this device yet.'],
  ])('%j', async (seen, words) => {
    calls.get.mockResolvedValue(router(seen))
    await step()
    await pass(120_000)
    expect(firstPoll()).toHaveTextContent('No successful poll after two minutes of waiting.')
    expect(within(firstPoll()).getByText(words)).toBeInTheDocument()
    expect(firstPoll()).not.toHaveTextContent('Time of last contact')
  })
})

describe('removing a device that never answered', () => {
  it('an administrator can remove it after confirming', async () => {
    signIn('tenant_admin')
    calls.confirm.mockResolvedValue(true)
    calls.remove.mockResolvedValue(undefined)
    const { onRemoved } = await step()
    expect(screen.queryByRole('button', { name: 'Remove device' })).not.toBeInTheDocument()
    await pass(120_000)
    fireEvent.click(screen.getByRole('button', { name: 'Remove device' }))
    await waitFor(() => expect(calls.remove).toHaveBeenCalledWith('org-1', 'device-1'))
    await waitFor(() => expect(onRemoved).toHaveBeenCalledOnce())
  })

  it('does nothing when the confirmation is declined', async () => {
    signIn('tenant_admin')
    calls.confirm.mockResolvedValue(false)
    await step()
    await pass(120_000)
    fireEvent.click(screen.getByRole('button', { name: 'Remove device' }))
    await pass(0)
    expect(calls.remove).not.toHaveBeenCalled()
  })

  it('an operator is told who can', async () => {
    await step()
    await pass(120_000)
    expect(screen.queryByRole('button', { name: 'Remove device' })).not.toBeInTheDocument()
    expect(screen.getByText('Only an administrator can remove a device.')).toBeInTheDocument()
  })
})

describe('an SNMP device after it is saved', () => {
  beforeEach(() => calls.get.mockResolvedValue(switch1()))

  it('never calls the connection test, and says what was and was not tested', async () => {
    await step()
    await pass(120_000)
    expect(calls.test).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: 'Connection test' })).toHaveTextContent(
      'Not tested. Interface discovery is the test for an SNMP device and it was not run before saving.',
    )
    expect(screen.queryByRole('button', { name: 'Test again' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Wait longer' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Finish later' })).toBeInTheDocument()
  })

  it('reports interface discovery as the test when it ran', async () => {
    await step({ discovered: 3 })
    expect(screen.getByRole('group', { name: 'Connection test' })).toHaveTextContent(
      'The device answered interface discovery before it was saved. 3 interfaces selected.',
    )
  })

  it('shows the first successful poll the same way', async () => {
    await step()
    calls.get.mockResolvedValue(switch1({ status: 'online', last_seen: POLLED }))
    await pass(2000)
    expect(firstPoll()).toHaveTextContent('First successful poll at ' + formatDateTime(POLLED))
    expect(screen.getByRole('link', { name: 'Open switch-1 on Overview' })).toBeInTheDocument()
  })
})

describe('Add device stays open on the result', () => {
  const open = (start: 'address' | 'network' = 'address') =>
    render(<AddDeviceForm tenantId="org-1" open start={start} onClose={vi.fn()} />)

  it('RouterOS: shows the result step for the saved device instead of closing', async () => {
    calls.create.mockResolvedValue(router())
    open()
    fireEvent.change(screen.getByLabelText('IP Address *'), { target: { value: '192.0.2.1' } })
    fireEvent.change(screen.getByLabelText(/SHA-256 certificate fingerprint/), { target: { value: 'cd'.repeat(32) } })
    fireEvent.change(screen.getByLabelText('Username *'), { target: { value: 'example-user' } })
    fireEvent.change(screen.getByLabelText('Password *'), { target: { value: 'example-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    const heading = await screen.findByRole('heading', { name: 'edge-1 · 192.0.2.1' })
    await waitFor(() => expect(heading).toHaveFocus())
    await pass(5000)
    expect(screen.getByRole('dialog', { name: 'Add Device' })).toBeInTheDocument()
    expect(calls.test).toHaveBeenCalledTimes(1)
    expect(screen.queryByLabelText('Password *')).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('example-password')
  })

  it('SNMP: shows the result step and sends no connection test', async () => {
    calls.create.mockResolvedValue(switch1())
    calls.get.mockResolvedValue(switch1())
    if (!HTMLElement.prototype.scrollIntoView) {
      HTMLElement.prototype.scrollIntoView = vi.fn()
      onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
    }
    open()
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'SNMP' }), { button: 0 })
    await pass(0)
    fireEvent.change(await screen.findByLabelText('IP Address *'), { target: { value: '192.0.2.10' } })
    const credential = screen.getByLabelText('Device credential *')
    act(() => credential.focus())
    fireEvent.keyDown(credential, { key: 'ArrowDown' })
    fireEvent.click(await screen.findByRole('option', { name: /Switches/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    expect(await screen.findByRole('heading', { name: 'switch-1 · 192.0.2.10' })).toBeInTheDocument()
    await pass(5000)
    expect(calls.test).not.toHaveBeenCalled()
  })

  it('several at once: lists them, tests none by itself, and tests one when asked', async () => {
    calls.scan.mockResolvedValue({
      cidr: '192.0.2.0/24', total_scanned: 254, total_discovered: 2,
      discovered: [
        { ip_address: '192.0.2.7', hostname: 'edge-7', api_port_open: true, api_ssl_port_open: false },
        { ip_address: '192.0.2.9', hostname: null, api_port_open: true, api_ssl_port_open: true },
      ],
    })
    calls.bulkAdd.mockResolvedValue({
      added: [router({ id: 'device-7', hostname: 'edge-7', ip_address: '192.0.2.7' })],
      failed: [{ ip_address: '192.0.2.9', error: 'Login refused by 192.0.2.9' }],
    })
    calls.test.mockResolvedValue(probe('auth_failed'))
    open('network')
    fireEvent.change(screen.getByLabelText('Network CIDR'), { target: { value: '192.0.2.0/24' } })
    fireEvent.click(screen.getByRole('button', { name: 'Scan' }))
    await screen.findByText('192.0.2.7')
    // The table can be wider than a phone. Its box takes focus so the arrow keys can scroll it.
    const box = screen.getByRole('region', { name: 'Scan results, scrolls sideways' })
    expect(box).toHaveAttribute('tabindex', '0')
    expect(within(box).getByText('192.0.2.7')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Select All' }))
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'example-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add 2 Devices' }))

    const list = await screen.findByRole('list', { name: 'Devices from this add' })
    const [saved, refused] = within(list).getAllByRole('listitem')
    expect(saved).toHaveTextContent('edge-7 · 192.0.2.7')
    expect(saved).toHaveTextContent('Saved. Not polled yet.')
    expect(refused).toHaveTextContent('192.0.2.9')
    expect(refused).toHaveTextContent('Not saved. Login refused by 192.0.2.9')
    expect(within(refused).queryByRole('button')).not.toBeInTheDocument()
    await pass(10_000)
    expect(calls.test).not.toHaveBeenCalled()
    expect(calls.get).not.toHaveBeenCalled()

    fireEvent.click(within(saved).getByRole('button', { name: 'Test edge-7' }))
    await pass(0)
    expect(calls.test).toHaveBeenCalledTimes(1)
    expect(calls.test).toHaveBeenCalledWith('org-1', 'device-7')
    expect(saved).toHaveTextContent(CONNECTION_REASONS.auth_failed.words)
    expect(saved).toHaveTextContent('Message from the server about auth_failed.')
  })

  it('stops asking once the dialog is closed', async () => {
    calls.create.mockResolvedValue(router())
    const onClose = vi.fn()
    render(<AddDeviceForm tenantId="org-1" open start="address" onClose={onClose} />)
    fireEvent.change(screen.getByLabelText('IP Address *'), { target: { value: '192.0.2.1' } })
    fireEvent.change(screen.getByLabelText('API Connection'), { target: { value: 'auto' } })
    fireEvent.change(screen.getByLabelText('Username *'), { target: { value: 'example-user' } })
    fireEvent.change(screen.getByLabelText('Password *'), { target: { value: 'example-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    await screen.findByRole('heading', { name: 'edge-1 · 192.0.2.1' })
    await pass(2000)
    fireEvent.click(screen.getByRole('button', { name: 'Finish later' }))
    expect(onClose).toHaveBeenCalledOnce()
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
    expect(screen.queryByRole('heading', { name: 'edge-1 · 192.0.2.1' })).not.toBeInTheDocument()
  })
})

describe('coming back to a result later', () => {
  it('/devices/add?device=… opens the result step for that device', async () => {
    calls.search = { device: 'device-1' }
    const Page = (AddRoute.options as { component: React.ComponentType }).component
    render(<Page />)
    expect(await screen.findByRole('heading', { name: 'edge-1 · 192.0.2.1' })).toBeInTheDocument()
    expect(calls.get).toHaveBeenCalledWith('org-1', 'device-1')
    expect(screen.queryByRole('group', { name: 'What are you adding?' })).not.toBeInTheDocument()
  })
})
