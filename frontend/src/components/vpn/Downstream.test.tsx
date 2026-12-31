import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { api, type VpnPeerResponse } from '@/lib/api'
import { VpnOnboardingWizard } from './VpnOnboardingWizard'
import { Downstream } from './Downstream'

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), isTenantAdmin: () => true }))
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('@/lib/api', () => ({
  vpnApi: {
    onboard: async () => ({
      hostname: 'Branch',
      peer_id: 'new-peer',
      routeros_commands: ['fixture'],
    }),
    listPeers: async () => [{ id: 'new-peer', last_handshake: '2026-01-01' }],
  },
  credentialProfilesApi: {
    list: async () => [{ id: 'secure', name: 'SNMP lab', credential_type: 'snmp_v3' }],
  },
  api: { get: vi.fn(), post: vi.fn() },
}))
it('prefills a saved Dude address and keeps enrollment separate from discovery', async () => {
  const target = {
    name: 'Remote AP',
    address: '192.168.2.4',
    alias: '10.10.1.254',
    id: 'target',
    device_id: null,
    apply: ['apply'],
    remove: ['remove'],
  }
  let reserved = false
  vi.mocked(api.get).mockImplementation(async (url) => ({
    data: url.endsWith('/dude')
      ? { devices: [{ id: 3, name: target.name, ip: target.address }], maps: [] }
      : reserved
        ? [target]
        : [],
  }))
  vi.mocked(api.post).mockImplementation(async (url) => {
    if (url.endsWith('targets')) reserved = true
    return { data: { apply: ['fixture'], ping: true, sys_object_id: '1.3.6', sys_name: 'AP' } }
  })
  const peer = {
    id: 'peer',
    is_enabled: true,
    assigned_ip: '10.10.1.2/24',
    device_hostname: 'Gateway',
  } as VpnPeerResponse
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Downstream tenant="org" peers={[peer]} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByText('Downstream monitoring'))
  fireEvent.change(screen.getByLabelText('Monitoring gateway'), { target: { value: 'peer' } })
  fireEvent.change(await screen.findByLabelText('Choose imported device'), {
    target: { value: '3' },
  })
  expect(screen.getByDisplayValue(target.address)).toBeTruthy()
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.getByText('Reserve address')).toBeDisabled()
  fireEvent.click(screen.getByLabelText(/Ping · ICMP/))
  fireEvent.click(screen.getByLabelText(/SNMP v2c/))
  fireEvent.click(screen.getByText('Reserve address'))
  fireEvent.click(await screen.findByText(/→ 10.10.1.254/))
  const enroll = screen.getByText('Enroll and start polling')
  expect(enroll).toBeDisabled()
  const input = screen.getByLabelText('Read-only SNMP v2c community')
  fireEvent.change(input, { target: { value: 'fixture' } })
  fireEvent.click(screen.getByText('Test ping and SNMP'))
  await waitFor(() => expect(enroll).toBeEnabled())
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/tenants/org/vpn/peers/peer/targets/target/probe',
    { community: 'fixture', enroll: false },
  )
  fireEvent.change(input, { target: { value: 'changed' } })
  expect(enroll).toBeDisabled()
  fireEvent.change(await screen.findByLabelText('SNMP device credential'), {
    target: { value: 'secure' },
  })
  fireEvent.click(screen.getByText('Test ping and SNMP'))
  await waitFor(() => expect(enroll).toBeEnabled())
  expect(api.post).toHaveBeenLastCalledWith(expect.stringMatching(/probe$/), {
    profile_id: 'secure',
    enroll: false,
  })
  fireEvent.click(screen.getAllByLabelText(/WinBox · TCP/)[1])
  expect(screen.queryByText('Enroll and start polling')).toBeNull()
  fireEvent.click(screen.getByText('Review forwarding'))
  const apply = await screen.findByText('Apply to RouterOS gateway')
  expect(apply).toBeDisabled()
  fireEvent.click(screen.getByLabelText(/I reviewed/))
  fireEvent.click(apply)
  await waitFor(() =>
    expect(api.post).toHaveBeenLastCalledWith(expect.stringMatching(/rules\/apply$/), {
      services: ['ping', 'snmp', 'winbox'],
    }),
  )
})

it('offers an optional gateway-specific step after the first handshake', async () => {
  vi.mocked(api.get).mockImplementation(async (url) => ({
    data: url.endsWith('/dude') ? null : [],
  }))
  const done = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VpnOnboardingWizard tenantId="org" onSuccess={done} onCancel={vi.fn()} />
    </QueryClientProvider>,
  )
  fireEvent.change(screen.getByLabelText(/Device Hostname/), { target: { value: 'Branch' } })
  fireEvent.change(screen.getByLabelText(/RouterOS Password/), { target: { value: 'fixture' } })
  fireEvent.click(screen.getByText('Next'))
  fireEvent.click(await screen.findByText(/pasted the commands/))
  fireEvent.click(await screen.findByText('Add downstream devices'))
  expect(await screen.findByText('Devices behind Branch')).toBeTruthy()
  await waitFor(() =>
    expect(api.get).toHaveBeenCalledWith('/api/tenants/org/vpn/peers/new-peer/targets'),
  )
  expect(done).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Finish'))
  expect(done).toHaveBeenCalledOnce()
})
