import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { TenantList } from '@/components/tenants/TenantList'

const calls = vi.hoisted(() => ({ list: vi.fn(), remove: vi.fn(), confirm: vi.fn(), create: vi.fn(), update: vi.fn() }))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return { ...actual, tenantsApi: { ...actual.tenantsApi, list: calls.list, delete: calls.remove, create: calls.create, update: calls.update } }
})
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: 'super_admin', tenant_id: null } }),
  isSuperAdmin: () => true,
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: calls.confirm }))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a>,
}))

const organizations = [
  { id: 'org-1', name: 'Example Networks', description: null, user_count: 2, device_count: 5, created_at: '2026-01-01T00:00:00Z' },
  { id: 'org-2', name: 'Example Wireless', description: null, user_count: 1, device_count: 0, created_at: '2026-01-02T00:00:00Z' },
]
let answer: (accepted: boolean) => void
beforeEach(() => {
  calls.list.mockReset().mockResolvedValue(organizations)
  calls.remove.mockReset().mockResolvedValue(undefined)
  calls.confirm.mockReset().mockImplementation(() => new Promise<boolean>((resolve) => (answer = resolve)))
})
const askToDelete = async (name: string) => {
  render(<TenantList />)
  fireEvent.click(await screen.findByRole('button', { name: 'Delete ' + name }))
  await waitFor(() => expect(calls.confirm).toHaveBeenCalledOnce())
}

it('says before deleting an organization what is deleted and what is left behind', async () => {
  await askToDelete('Example Networks')
  expect(calls.confirm).toHaveBeenCalledWith(
    'Delete organization "Example Networks"? This will permanently delete all users and devices. ' +
      "Backups on disk and the organization's encryption key are not removed.",
    'Example Networks',
    'Delete organization',
  )
})

it('sends the delete only after the person confirms, and for that organization alone', async () => {
  await askToDelete('Example Wireless')
  expect(calls.remove).not.toHaveBeenCalled()
  answer(true)
  await waitFor(() => expect(calls.remove).toHaveBeenCalledOnce())
  expect(calls.remove.mock.calls[0][0]).toBe('org-2')
})

it('sends nothing when the person declines', async () => {
  await askToDelete('Example Networks')
  answer(false)
  await new Promise((done) => setTimeout(done, 20))
  expect(calls.remove).not.toHaveBeenCalled()
})

it('never takes a failed read for having no organizations', async () => {
  calls.list.mockRejectedValue(new Error('The database is restarting'))
  render(<TenantList />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.queryByText(/No organizations/)).toBeNull()
})

it('explains when a branch should be a Site before creation, without adding help during edits', async () => {
  render(<TenantList />)
  await screen.findByText('Example Networks')
  fireEvent.click(screen.getByRole('button', { name: 'New Organization' }))
  expect(screen.getByRole('dialog')).toHaveAccessibleDescription(/Sites.*branches.*separate.*users.*devices.*Owned/)
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  fireEvent.click(screen.getByRole('button', { name: 'Edit Example Networks' }))
  expect(screen.getByRole('dialog')).not.toHaveTextContent('branches')
})

it('gives the reason a name was refused, for a new organization and for a change', async () => {
  const { AxiosError } = await import('axios')
  const taken = new AxiosError('x', undefined, undefined, undefined, { status: 409, data: { detail: 'An organization with this name already exists' } } as never)
  calls.create.mockReset().mockRejectedValue(taken)
  calls.update.mockReset().mockRejectedValue(taken)
  render(<TenantList />)
  await screen.findByText('Example Networks')
  fireEvent.click(screen.getByRole('button', { name: 'New Organization' }))
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Example Wireless' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create organization' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  fireEvent.click(screen.getByRole('button', { name: 'Edit Example Networks' }))
  expect(screen.getByLabelText('Name')).toHaveValue('Example Networks')
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Example Wireless' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
  expect(calls.update).toHaveBeenCalledWith('org-1', expect.objectContaining({ name: 'Example Wireless' }))
})
