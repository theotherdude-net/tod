/**
 * The one-time security setup shows the Secret Key and takes the confirmation
 * before it enrols the account. Until the enrolment request is sent the server
 * knows nothing of the new key, so the account still signs in with its password.
 */
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, type AxiosResponse } from 'axios'

import { SrpUpgradeDialog } from '../auth/SrpUpgradeDialog'
import { toast } from 'sonner'
import { authApi } from '@/lib/api'
import { performRegistration } from '@/lib/crypto/registration'

vi.mock('@/lib/api', () => ({ authApi: { registerSRP: vi.fn() } }))
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))
vi.mock('@/lib/crypto/registration', () => ({ performRegistration: vi.fn() }))

const account = { email: 'new-person@example.com', password: 'fake-password-not-a-secret' }
const kitKey = 'A3-FAKE00-FAKE00-FAKE00-FAKE00-FAKE00'
const enrolment = {
  current_password: account.password,
  srp_salt: 'fake-salt',
  srp_verifier: 'fake-verifier',
  public_key: 'fake-public-key',
}
const complete = vi.fn()
const cancel = vi.fn()

function reply(status: number, detail: string) {
  return new AxiosError('refused', String(status), undefined, undefined, {
    status,
    data: { detail },
  } as AxiosResponse)
}

async function openKit() {
  render(
    <SrpUpgradeDialog open email={account.email} password={account.password} onComplete={complete} onCancel={cancel} />,
  )
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Create my Secret Key' }))
  await screen.findByRole('heading', { name: 'Save Your Emergency Kit' })
  return user
}

async function confirmSaved(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('checkbox', { name: /I have saved my Secret Key/ }))
  await user.click(screen.getByRole('button', { name: 'I Have Saved My Emergency Kit' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(performRegistration).mockResolvedValue({
    secretKey: kitKey,
    secretKeyRaw: new Uint8Array(16),
    srpRegistration: { srp_salt: enrolment.srp_salt, srp_verifier: enrolment.srp_verifier },
    keyBundle: { public_key: enrolment.public_key },
  } as never)
  vi.mocked(authApi.registerSRP).mockResolvedValue({ message: 'ok' })
  complete.mockResolvedValue(undefined)
})
afterEach(cleanup)

it('sends nothing to the server while the dialog explains the setup', () => {
  render(
    <SrpUpgradeDialog open email={account.email} password={account.password} onComplete={complete} onCancel={cancel} />,
  )
  expect(screen.getByText(/That Emergency Kit no longer works/)).toBeInTheDocument()
  expect(performRegistration).not.toHaveBeenCalled()
  expect(authApi.registerSRP).not.toHaveBeenCalled()
})

it('shows the Secret Key before the account is enrolled', async () => {
  await openKit()
  expect(screen.getByText(kitKey)).toBeInTheDocument()
  expect(authApi.registerSRP).not.toHaveBeenCalled()
  expect(complete).not.toHaveBeenCalled()
})

it('does not enrol on the tick alone', async () => {
  const user = await openKit()
  await user.click(screen.getByRole('checkbox', { name: /I have saved my Secret Key/ }))
  expect(authApi.registerSRP).not.toHaveBeenCalled()
})

it('enrols with the key that was shown once the person confirms, then signs in', async () => {
  const user = await openKit()
  await confirmSaved(user)

  await waitFor(() => expect(complete).toHaveBeenCalledWith(kitKey, false))
  expect(authApi.registerSRP).toHaveBeenCalledTimes(1)
  expect(authApi.registerSRP).toHaveBeenCalledWith(enrolment)
  expect(vi.mocked(authApi.registerSRP).mock.invocationCallOrder[0]).toBeLessThan(
    complete.mock.invocationCallOrder[0],
  )
})

it('retries a failed enrolment with the same key and makes no new one', async () => {
  vi.mocked(authApi.registerSRP).mockRejectedValueOnce(new AxiosError('Network Error'))
  const user = await openKit()
  await confirmSaved(user)

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Setup was not completed, and your password still works. Try again: the Secret Key you just saved stays the same.',
  )
  expect(complete).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Try again' }))

  await waitFor(() => expect(complete).toHaveBeenCalledWith(kitKey, false))
  expect(performRegistration).toHaveBeenCalledTimes(1)
  expect(vi.mocked(authApi.registerSRP).mock.calls).toEqual([[enrolment], [enrolment]])
})

it('signs in with the saved key when the server says the account is already enrolled', async () => {
  // An answer such as a gateway error can hide an enrolment that succeeded.
  vi.mocked(authApi.registerSRP)
    .mockRejectedValueOnce(reply(502, 'Bad gateway'))
    .mockRejectedValueOnce(reply(409, 'SRP already registered'))
  const user = await openKit()
  await confirmSaved(user)
  await user.click(await screen.findByRole('button', { name: 'Try again' }))

  await waitFor(() => expect(complete).toHaveBeenCalledWith(kitKey, false))
  expect(cancel).not.toHaveBeenCalled()
})

it('says what to do when the saved key does not open an already enrolled account', async () => {
  vi.mocked(authApi.registerSRP).mockRejectedValueOnce(reply(409, 'SRP already registered'))
  // The server refused the proof made from the saved key.
  complete.mockRejectedValueOnce(reply(401, 'Invalid credentials'))
  const user = await openKit()
  await confirmSaved(user)

  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1))
  expect(toast.error).toHaveBeenCalledWith(
    'This account already has a Secret Key, and the one you just saved may not be it. Use "Forgot password?" on the sign-in page to reset the account and set it up again.',
    { duration: Infinity },
  )
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
})

it.each([
  ['a rate limit', () => reply(429, 'Rate limit exceeded')],
  ['a gateway error', () => reply(502, 'Bad gateway')],
  ['no answer', () => new AxiosError('Network Error')],
])('does not send an enrolled person to reset when the sign-in fails on %s', async (_, failure) => {
  vi.mocked(authApi.registerSRP).mockRejectedValueOnce(reply(409, 'SRP already registered'))
  complete.mockRejectedValueOnce(failure())
  const user = await openKit()
  await confirmSaved(user)

  // Back at the sign-in page, where the saved key can be tried again.
  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1))
  expect(toast.error).toHaveBeenCalledTimes(1)
  expect(toast.error).toHaveBeenCalledWith(
    'Sign-in did not complete. Sign in again with your password and the Secret Key you just saved.',
  )
})

it('keeps the ordinary message when sign-in fails after a clean enrolment', async () => {
  complete.mockRejectedValueOnce(new Error('Network Error'))
  const user = await openKit()
  await confirmSaved(user)

  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1))
  expect(toast.error).toHaveBeenCalledWith('Login failed after upgrade. Please try signing in again.')
})

it('lets the person leave after a failed enrolment', async () => {
  vi.mocked(authApi.registerSRP).mockRejectedValueOnce(new AxiosError('Network Error'))
  const user = await openKit()
  await confirmSaved(user)
  await user.click(await screen.findByRole('button', { name: 'Cancel' }))
  expect(cancel).toHaveBeenCalledTimes(1)
})
