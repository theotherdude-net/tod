import { beforeEach, expect, it, vi } from 'vitest'
import { AxiosError } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { UserList } from './UserList'

const at = vi.hoisted(() => ({ role: 'tenant_admin', confirm: vi.fn() }))
const calls = vi.hoisted(() => ({ list: vi.fn(), seats: vi.fn(), update: vi.fn(), deactivate: vi.fn(), create: vi.fn() }))
vi.mock('@/lib/api', async () => ({ ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')), usersApi: calls }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'me', role: at.role, tenant_id: 'org' } }), isSuperAdmin: () => at.role === 'super_admin', isTenantAdmin: () => true,
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
const refusal = (detail: string) => new AxiosError('x', undefined, undefined, undefined, { status: 409, data: { detail } } as never)
const person = (id: string, name: string, role: string, more = {}) => ({ id, name, email: id + '@example.com', role, is_active: true, client_it: false, last_login: null, created_at: '', ...more })
const row = async (name: string) => within((await screen.findByText(name)).closest('li')!)

beforeEach(() => {
  vi.clearAllMocks()
  at.role = 'tenant_admin'
  at.confirm.mockResolvedValue(true)
  calls.seats.mockResolvedValue(null)
  calls.list.mockResolvedValue([
    person('me', 'Myself', 'tenant_admin'), person('ann', 'Ann', 'viewer'), person('gone', 'Gil', 'operator', { is_active: false }), person('root', 'Rey', 'super_admin'),
  ])
})

it('never takes a failed read for an organization without people', async () => {
  calls.list.mockRejectedValue(new Error('The database is restarting'))
  render(<UserList tenantId="org" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.queryByText(/No users/)).toBeNull()
})

it('offers no change to your own access or to a super admin', async () => {
  render(<UserList tenantId="org" />)
  expect((await row('Myself')).queryByRole('button', { name: /Deactivate/ })).toBeNull()
  expect((await row('Rey')).queryByRole('button')).toBeNull()
  await userEvent.click((await row('Myself')).getByRole('button', { name: 'Edit Myself' }))
  expect(within(screen.getByRole('dialog')).queryByLabelText('Role')).toBeNull()
})

it('brings any deactivated person back', async () => {
  calls.update.mockResolvedValue({})
  render(<UserList tenantId="org" />)
  await userEvent.click((await row('Gil')).getByRole('button', { name: 'Reactivate Gil' }))
  await waitFor(() => expect(calls.update).toHaveBeenCalledWith('org', 'gone', { is_active: true }))
})

it('asks before making someone an administrator, and keeps the form with the reason when refused', async () => {
  calls.update.mockRejectedValue(refusal('Not today'))
  const user = userEvent.setup()
  render(<UserList tenantId="org" />)
  await user.click((await row('Ann')).getByRole('button', { name: 'Edit Ann' }))
  const form = within(screen.getByRole('dialog'))
  await user.selectOptions(form.getByLabelText('Role'), 'tenant_admin')
  expect(form.getByText(/signs them out/)).toBeVisible()
  await user.click(form.getByRole('button', { name: 'Save' }))
  expect(at.confirm).toHaveBeenCalledWith(expect.stringContaining('ann@example.com'), 'ann@example.com', 'Make administrator')
  expect(await form.findByRole('alert')).toHaveTextContent('Not today')
  expect(calls.update).toHaveBeenCalledWith('org', 'ann', { role: 'tenant_admin' })
})

it('gives the reason a deactivation was refused', async () => {
  calls.deactivate.mockRejectedValue(refusal('Only a super admin can change a super admin.'))
  render(<UserList tenantId="org" />)
  await userEvent.click((await row('Ann')).getByRole('button', { name: 'Deactivate Ann' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Only a super admin')
})
