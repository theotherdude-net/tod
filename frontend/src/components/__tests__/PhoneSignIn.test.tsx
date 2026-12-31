import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { proveAccount } from '@/lib/crypto/accountProof'
import { askForFactor } from '@/lib/mfa'
import { keyStore } from '@/lib/crypto/keyStore'
import { PhoneSignIn } from '../auth/PhoneSignIn'
import PhoneApproval from '../settings/PhoneApproval'

vi.mock('@/lib/crypto/accountProof', () => ({ proveAccount: vi.fn() }))
vi.mock('@/lib/mfa', () => ({ askForFactor: vi.fn(), supportsPasskeys: () => true }))
vi.mock('qrcode.react', () => ({ QRCodeSVG: ({ value }: { value: string }) => <span data-testid="qr">{value}</span> }))

const start = { code: 'RX4KH7MY', phone_secret: 'synthetic-owner', expires_in: 120 }
const owner = { code: start.code, phone_secret: start.phone_secret }
const account = { id: 'sample', email: 'operator@example.test', remembered: true }
const settings = { phone_origin: window.location.origin, available: true, passkeys: [], required: false }
const base = '/api/auth/phone/'
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const done = vi.fn()
const back = vi.fn()

beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: settings })
  vi.spyOn(api, 'post').mockResolvedValue({ data: { message: 'Approved' } })
  vi.spyOn(keyStore, 'clearAll')
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

it('requires a tap, shows only a code and requests confirmation before finishing', async () => {
  vi.useFakeTimers()
  vi.mocked(api.post).mockResolvedValueOnce({ data: start })
    .mockResolvedValueOnce({ data: { state: 'waiting' } })
    .mockResolvedValueOnce({ data: { state: 'approved', email: account.email } })
  render(<PhoneSignIn back={back} signedIn={done} />)
  expect(api.post).not.toHaveBeenCalled()
  await act(async () => { fireEvent.click(button('Show code')) })
  expect(screen.getByText('RX4K H7MY')).toBeInTheDocument()
  expect(document.body.textContent).not.toContain(owner.phone_secret)
  expect(JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).not.toContain(start.phone_secret)
  await act(() => vi.advanceTimersByTimeAsync(6_000))
  expect(api.post).toHaveBeenCalledTimes(3)
  expect(api.post).toHaveBeenLastCalledWith(base + 'status', owner, expect.anything())
  expect(screen.getByText(account.email)).toBeInTheDocument()
  expect(done).not.toHaveBeenCalled()
  await act(() => vi.advanceTimersByTimeAsync(9_000))
  expect(api.post).toHaveBeenCalledTimes(3)
  await act(async () => { fireEvent.click(button('Sign in on this phone')) })
  expect(api.post).toHaveBeenLastCalledWith(base + 'finish', owner, expect.anything())
  expect(keyStore.clearAll).toHaveBeenCalledOnce()
  expect(done).toHaveBeenCalledOnce()
})

it('cancels on exit, never polls an abandoned request and expires locally', async () => {
  vi.useFakeTimers()
  vi.mocked(api.post).mockResolvedValueOnce({ data: start })
  const view = render(<PhoneSignIn back={back} signedIn={done} />)
  await act(async () => { fireEvent.click(button('Show code')) })
  await act(async () => { fireEvent.click(button('Cancel')) })
  expect(api.post).toHaveBeenLastCalledWith(base + 'cancel', owner, expect.anything())
  await act(() => vi.advanceTimersByTimeAsync(180_000))
  expect(api.post).toHaveBeenCalledTimes(2)
  expect(back).toHaveBeenCalledOnce()
  view.unmount()
  vi.mocked(api.post).mockResolvedValueOnce({ data: { ...start, expires_in: 1 } })
  render(<PhoneSignIn back={back} signedIn={done} />)
  await act(async () => { fireEvent.click(button('Show code')) })
  await act(() => vi.advanceTimersByTimeAsync(1500))
  expect(screen.getByRole('alert')).toHaveTextContent(/expired/)
  expect(screen.queryByText('RX4K H7MY')).toBeNull()
  expect(done).not.toHaveBeenCalled()
})

it('renders the fixed local URL and requires a fresh account proof before desktop approval', async () => {
  const user = userEvent.setup()
  vi.mocked(proveAccount).mockResolvedValue({ token: 'test' } as Awaited<ReturnType<typeof proveAccount>>)
  render(<PhoneApproval {...account} />)
  expect((await screen.findByTestId('qr')).textContent).toBe(window.location.origin + '/login?phone=1')
  expect(api.post).not.toHaveBeenCalled()
  await user.type(screen.getByLabelText('Code on your phone'), 'rx4k h7my')
  await user.type(screen.getByLabelText('Current password'), 'example')
  await user.click(button('Approve sign-in'))
  await waitFor(() => expect(proveAccount).toHaveBeenCalledWith(account.email, 'example', 'phone', ''))
  expect(api.post).toHaveBeenCalledWith(base + 'approve',
    { account_id: account.id, code: start.code, reauth_token: 'test' }, expect.anything())
  expect(screen.queryByTestId('qr')).toBeNull()
})

it('uses a fresh passkey on the desktop, never a recovery code or fallback', async () => {
  const user = userEvent.setup()
  const mfa = { challenge_id: 'test', action: 'verify', can_recover: false, options: {} }
  vi.mocked(api.get).mockResolvedValueOnce({ data: { ...settings, passkeys: [{ name: 'Key' }] } })
  vi.mocked(api.post).mockResolvedValueOnce({ data: { mfa } })
  vi.mocked(askForFactor).mockRejectedValueOnce(new Error('Verification canceled.'))
  render(<PhoneApproval {...account} />)
  await user.type(await screen.findByLabelText('Code on your phone'), start.code)
  await user.click(button('Approve sign-in'))
  expect(await screen.findByRole('alert')).toHaveTextContent(/canceled/)
  expect(screen.queryByLabelText('Current password')).toBeNull()
  expect(askForFactor).toHaveBeenCalledWith(mfa)
  expect(proveAccount).not.toHaveBeenCalled()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('never offers a QR at a different address or with pending mandatory enrollment', async () => {
  for (const change of [{ phone_origin: 'https://other.example.test' }, { required: true }]) {
    vi.mocked(api.get).mockResolvedValueOnce({ data: { ...settings, ...change } })
    const view = render(<PhoneApproval {...account} />)
    expect(await screen.findByRole('alert')).toBeVisible()
    expect(screen.queryByTestId('qr')).toBeNull()
    view.unmount()
  }
})
