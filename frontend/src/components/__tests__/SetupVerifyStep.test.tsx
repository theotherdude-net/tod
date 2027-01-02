import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { SetupWizard } from '@/components/setup/SetupWizard'
import { useAuth } from '@/lib/auth'
import { formatDateTime } from '@/lib/utils'

const calls = vi.hoisted(() => ({ create: vi.fn(), get: vi.fn(), test: vi.fn(), navigate: vi.fn() }))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: { ...actual.devicesApi, create: calls.create, get: calls.get, testConnection: calls.test },
    tenantsApi: {
      ...actual.tenantsApi,
      list: vi.fn().mockResolvedValue([{ id: 'org-1', name: 'Example Networks' }]),
    },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: { ...actual.credentialProfilesApi, list: vi.fn().mockResolvedValue([]) },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => calls.navigate,
  Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a>,
}))

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

// Goes through setup to the Verify step for a device the server has just saved.
async function verifyStep() {
  render(<SetupWizard />)
  fireEvent.change(await screen.findByLabelText('IP Address *'), { target: { value: '192.0.2.1' } })
  fireEvent.change(screen.getByLabelText('Username *'), { target: { value: 'example-user' } })
  fireEvent.change(screen.getByLabelText('Password *'), { target: { value: 'example-password' } })
  fireEvent.change(screen.getByLabelText(/SHA-256 certificate fingerprint/), { target: { value: 'ef'.repeat(32) } })
  fireEvent.click(screen.getByRole('button', { name: 'Add Device' }))
  await waitFor(() => expect(calls.get).toHaveBeenCalled())
  expect(calls.create).toHaveBeenCalledWith('org-1', expect.objectContaining({
    tls_mode: 'verify_first', expected_certificate_sha256: 'ef'.repeat(32),
  }))
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  Object.values(calls).forEach((call) => call.mockReset())
  calls.create.mockResolvedValue({ id: 'device-1', hostname: 'edge-1' })
  calls.get.mockResolvedValue({ id: 'device-1', status: 'unknown' })
  useAuth.setState({
    user: { id: 'u', email: 'person@example.com', name: 'Person', role: 'super_admin', tenant_id: null, auth_version: 1 },
    isAuthenticated: true,
    isLoading: false,
  })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  useAuth.setState(useAuth.getInitialState())
})

const POLLED = '2026-12-24T20:15:00Z'
const saved = (over: object = {}) => ({
  id: 'device-1', hostname: 'edge-1', ip_address: '192.0.2.1', device_type: 'routeros',
  status: 'unknown', last_seen: null, ...over,
})

describe('setup, Verify step', () => {
  beforeEach(() => {
    calls.get.mockResolvedValue(saved())
    calls.test.mockResolvedValue({
      ok: true, stage: 'done', reason: 'ok', message: 'Logged in and read the identity.',
      probe_available: true,
    })
  })

  it('is the result step Add device shows: one connection test, then the wait', async () => {
    await verifyStep()
    expect(await screen.findByRole('heading', { name: 'edge-1 · 192.0.2.1' })).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('group', { name: 'Connection test' })).toHaveTextContent('Stage reached: finished'),
    )
    expect(screen.getByRole('status')).toHaveTextContent('Waiting for the first successful poll.')
    expect(calls.test).toHaveBeenCalledTimes(1)
    expect(calls.get).toHaveBeenCalledWith('org-1', 'device-1')
  })

  it('asks for the device at once and then every two seconds while it waits', async () => {
    await verifyStep()
    expect(calls.get).toHaveBeenCalledTimes(1)
    await pass(2000)
    expect(calls.get).toHaveBeenCalledTimes(2)
    await pass(4000)
    expect(calls.get).toHaveBeenCalledTimes(4)
  })

  it('shows the first successful poll, asks no more, and goes to the dashboard', async () => {
    await verifyStep()
    calls.get.mockResolvedValue(saved({ status: 'online', last_seen: POLLED }))
    await pass(2000)
    expect(screen.getByRole('status')).toHaveTextContent('First successful poll at ' + formatDateTime(POLLED))
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
    fireEvent.click(screen.getByRole('button', { name: 'Go to Dashboard' }))
    expect(calls.navigate).toHaveBeenCalledWith({ to: '/' })
  })

  it('keeps waiting through a failed read and through an offline answer', async () => {
    await verifyStep()
    await pass(0)
    calls.get.mockRejectedValueOnce(new Error('network'))
    await pass(2000)
    calls.get.mockResolvedValueOnce(saved({ status: 'offline', last_seen: POLLED }))
    await pass(2000)
    expect(screen.getByRole('status')).toHaveTextContent('Waiting for the first successful poll.')
    expect(calls.get).toHaveBeenCalledTimes(3)
  })

  it('can be left while it waits', async () => {
    await verifyStep()
    fireEvent.click(await screen.findByRole('button', { name: 'Finish later' }))
    expect(calls.navigate).toHaveBeenCalledWith({ to: '/' })
  })

  it('stops after two minutes, says so, and waits again when asked', async () => {
    await verifyStep()
    await pass(120_000)
    expect(screen.getByRole('status')).toHaveTextContent('No successful poll after two minutes of waiting.')
    const asked = calls.get.mock.calls.length
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
    fireEvent.click(screen.getByRole('button', { name: 'Test again' }))
    await pass(0)
    expect(screen.getByRole('status')).toHaveTextContent('Waiting for the first successful poll.')
    expect(calls.get).toHaveBeenCalledTimes(asked + 1)
    await pass(2000)
    expect(calls.get).toHaveBeenCalledTimes(asked + 2)
  })

  it('asks no more once the page is left', async () => {
    await verifyStep()
    const asked = calls.get.mock.calls.length
    cleanup()
    await pass(10_000)
    expect(calls.get).toHaveBeenCalledTimes(asked)
  })
})
