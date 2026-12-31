import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { usersApi } from '@/lib/api'
import { CreateUserForm } from './CreateUserForm'

it('defaults to Client IT for managed customers and reports a full group without closing', async () => {
  const create = vi
    .spyOn(usersApi, 'create')
    .mockRejectedValue({ response: { data: { detail: 'No seats left' } } })
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CreateUserForm managed superAdmin tenantId="a" open onClose={vi.fn()} />
    </QueryClientProvider>,
  )
  expect(screen.getByLabelText(/Account type/)).toHaveValue('client')
  await user.type(screen.getByLabelText(/Full Name/), 'Pat Smith')
  await user.type(screen.getByLabelText(/Email/), 'pat@example.com')
  await user.type(screen.getByLabelText(/Password/), 'temporary-test-value')
  await user.click(screen.getByRole('button', { name: /Add User/i }))
  expect(await screen.findByRole('alert')).toHaveTextContent('No seats left')
  expect(create).toHaveBeenCalledWith('a', expect.objectContaining({ client_it: true, role: 'viewer' }))
  create.mockRestore()
})

it('prevents adding a third client account but allows internal staff', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CreateUserForm managed full superAdmin tenantId="a" open onClose={vi.fn()} />
    </QueryClientProvider>,
  )
  const button = screen.getByRole('button', { name: 'Add User' })
  expect(button).toBeDisabled()
  await userEvent.selectOptions(screen.getByLabelText(/Account type/), 'internal')
  expect(button).toBeEnabled()
})
