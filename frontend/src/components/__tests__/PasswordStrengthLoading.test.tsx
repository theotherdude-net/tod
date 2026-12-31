import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { ChangePasswordForm } from '../settings/ChangePasswordForm'
import { authApi } from '@/lib/api'

const lists = vi.hoisted(() => ({ load: vi.fn() }))
vi.mock('@/lib/passwordStrength', () => ({ loadPasswordCheck: lists.load }))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({
  user: { auth_version: 1, email: 'person@example.invalid', role: 'viewer' }, logout: vi.fn(),
}) }))
vi.mock('@/lib/api', () => ({ authApi: { changePassword: vi.fn() } }))

const check = (password: string) => ({
  score: password.startsWith('long') ? 4 : 1,
  feedback: { warning: null, suggestions: ['Add more words'] },
})

beforeEach(() => { vi.clearAllMocks() })
afterEach(cleanup)

function fill(next: string) {
  fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: 'fixture-old' } })
  fireEvent.change(screen.getByLabelText('New Password'), { target: { value: next } })
  fireEvent.change(screen.getByLabelText('Confirm New Password'), { target: { value: next } })
}
const submit = () => screen.getByRole('button', { name: 'Change Password' })

it('shows the form before the word lists arrive, and accepts nothing until they do', async () => {
  let arrive!: (value: typeof check) => void
  lists.load.mockReturnValue(new Promise(resolve => { arrive = resolve }))
  render(<ChangePasswordForm />)
  fill('long-fixture-passphrase')
  expect(screen.getByText('Checking strength…')).toBeInTheDocument()
  expect(submit()).toBeDisabled()
  fireEvent.submit(submit().closest('form')!)
  expect(authApi.changePassword).not.toHaveBeenCalled()

  arrive(check)
  await waitFor(() => expect(submit()).toBeEnabled())
  fireEvent.click(submit())
  await waitFor(() => expect(authApi.changePassword).toHaveBeenCalledTimes(1))
})

it('still refuses a weak password', async () => {
  lists.load.mockResolvedValue(check)
  render(<ChangePasswordForm />)
  fill('weak-fixture')
  expect(await screen.findByText('Add more words')).toBeInTheDocument()
  expect(submit()).toBeDisabled()
})

it('says when the check could not load, stays closed, and can try again', async () => {
  lists.load.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(check)
  render(<ChangePasswordForm />)
  fill('long-fixture-passphrase')
  expect(await screen.findByText(/password check didn’t load/i)).toBeInTheDocument()
  expect(submit()).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(submit()).toBeEnabled())
})
