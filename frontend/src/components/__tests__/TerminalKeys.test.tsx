import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TerminalKeys } from '../settings/TerminalKeys'
import { api } from '@/lib/api'

vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'me', role: 'operator', tenant_id: 'own' } }),
}))
vi.mock('@/lib/store', () => ({ useUIStore: () => 'other' }))
vi.mock('@/lib/api', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }))
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('uses the account organization, rejects private material and confirms revocation', async () => {
  const info = { host: 'SHA256:fixture', port: 2222, address: '10.1.2.3', loopback: false }
  vi.mocked(api.get)
    .mockResolvedValueOnce({ data: { ...info, keys: [] } })
    .mockResolvedValue({
      data: { ...info, keys: [{ id: 'id', name: 'Mac', fingerprint: 'fingerprint' }] },
    })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TerminalKeys />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByText('Terminal access'))
  await screen.findByText('ssh -p 2222 tod@10.1.2.3')
  const url = '/api/tenants/own/terminal-keys'
  expect(api.get).toHaveBeenCalledWith(url)
  fireEvent.change(screen.getByLabelText('Key name'), { target: { value: 'Mac' } })
  const field = screen.getByLabelText('SSH public key')
  const button = screen.getByText('Add SSH key')
  fireEvent.change(field, { target: { value: '-----BEGIN OPENSSH PRIVATE KEY-----' } })
  fireEvent.click(button)
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(field, { target: { value: 'ssh-ed25519 AAAA' } })
  fireEvent.click(button)
  await screen.findByText('fingerprint')
  expect(api.post).toHaveBeenCalledWith(url, { name: 'Mac', public_key: 'ssh-ed25519 AAAA' })
  vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  fireEvent.click(screen.getByText('Revoke'))
  expect(api.delete).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Revoke'))
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith(url + '/id'))
})

vi.mock('@/components/ui/confirm-action', () => ({confirmAction: async () => window.confirm()}))
