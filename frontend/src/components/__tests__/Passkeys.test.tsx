import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, authApi } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { keyStore } from '@/lib/crypto/keyStore'
import { proveAccount } from '@/lib/crypto/accountProof'
import { finishVerification, type FactorPrompt } from '@/lib/mfa'
import { FactorHost } from '../auth/FactorHost'
import { PasskeySettings } from '../settings/PasskeySettings'

vi.mock('@/lib/crypto/accountProof', () => ({ proveAccount: vi.fn() }))
vi.mock('@/lib/crypto/keys', () => ({ deriveKeysInWorker: async () => ({ auk: {}, srpX: {} }) }))
vi.mock('@/lib/crypto/registration', () => ({ assertWebCryptoAvailable: vi.fn() }))
vi.mock('@/lib/crypto/srp', () => ({
  SRPClient: class {
    computeSession() { return { clientProof: 'test' } }
    getPublicEphemeral() { return 'ephemeral' }
    verifyServerProof(proof: string) { return proof === 'verified' }
  },
}))
vi.mock('@/lib/crypto/keyStore', () => ({
  keyStore: {
    getSecretKey: async () => new Uint8Array(16), storeSecretKey: vi.fn(),
    setAUK: vi.fn(), clearAll: vi.fn(),
  },
}))

const profile = { id: 'fixture', email: 'operator@example.test', name: 'Fixture', role: 'operator', tenant_id: 'org', auth_version: 2 }
const prompt: FactorPrompt = {
  action: 'verify', can_recover: true, challenge_id: 'first',
  options: { challenge: 'fixture', userVerification: 'required' },
}
const settings = { available: true, required: false, recovery_count: 0, policy: 'optional', passkeys: [], can_set_policy: false }
class Credential {
  static parseRequestOptionsFromJSON = vi.fn(o => o)
  static parseCreationOptionsFromJSON = vi.fn(o => o)
  toJSON() { return { id: 'local-test-key' } }
}

const get = vi.fn()
const create = vi.fn()

beforeEach(() => {
  vi.stubGlobal('PublicKeyCredential', Credential)
  vi.stubGlobal('isSecureContext', true)
  Object.defineProperty(navigator, 'credentials', { configurable: true, value: { get, create } })
  get.mockResolvedValue(new Credential())
  create.mockResolvedValue(new Credential())
  vi.spyOn(api, 'post')
  vi.spyOn(api, 'get')
  vi.spyOn(authApi, 'srpInit').mockResolvedValue({ salt: '00', session_id: 'test', server_public: 'test', pbkdf2_salt: '', hkdf_salt: '' })
  vi.spyOn(authApi, 'srpVerify').mockResolvedValue({ mfa: prompt, server_proof: 'verified' })
  vi.spyOn(authApi, 'me').mockResolvedValue(profile)
  useAuth.setState({ ...useAuth.getInitialState(), isLoading: false })
})
afterEach(() => {
  cleanup()
  Reflect.deleteProperty(navigator, 'credentials')
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

it('waits for the verified response before unlocking local data and opening TOD', async () => {
  const user = userEvent.setup()
  render(<FactorHost />)
  vi.mocked(api.post).mockResolvedValue({ data: { server_proof: 'verified', encrypted_key_set: null } })
  let signIn!: Promise<void>
  act(() => { signIn = useAuth.getState().srpLogin(profile.email, 'synthetic') })
  const button = await screen.findByRole('button', { name: 'Use passkey' })
  expect(useAuth.getState().isAuthenticated).toBe(false)
  expect(keyStore.setAUK).not.toHaveBeenCalled()
  expect(authApi.me).not.toHaveBeenCalled()
  expect(get).not.toHaveBeenCalled()
  await user.click(button)
  await signIn
  expect(get).toHaveBeenCalledWith(expect.objectContaining({ publicKey: prompt.options }))
  expect(api.post).toHaveBeenCalledWith('/api/auth/mfa/finish', { challenge_id: 'first', credential: { id: 'local-test-key' } }, expect.anything())
  expect(keyStore.setAUK).toHaveBeenCalledTimes(1)
  expect(useAuth.getState().isAuthenticated).toBe(true)
})

it('checks the SRP server proof before asking for the second factor', async () => {
  vi.mocked(authApi.srpVerify).mockResolvedValue({ mfa: prompt, server_proof: 'invalid' })
  render(<FactorHost />)
  await expect(useAuth.getState().srpLogin(profile.email, 'sample')).rejects.toThrow(/Server authentication failed/)
  expect(get).not.toHaveBeenCalled()
  expect(keyStore.setAUK).not.toHaveBeenCalled()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('allows cancel with Escape and never silently falls back to the password', async () => {
  const user = userEvent.setup()
  render(<FactorHost />)
  let answer!: Promise<string>
  act(() => { answer = finishVerification({ mfa: prompt }).then(() => 'wrong', (e: Error) => e.message) })
  await screen.findByRole('dialog')
  await user.keyboard('{Escape}')
  expect(await answer).toMatch(/cancel/i)
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('requires confirmation before replacing a passkey and saving new recovery codes', async () => {
  const user = userEvent.setup()
  render(<FactorHost />)
  const sample = '0'.repeat(32)
  const codes = ['A'.repeat(32), 'B'.repeat(32)]
  vi.mocked(api.post).mockResolvedValueOnce({ data: {
    mfa: { action: 'replace', challenge_id: 'second', options: {}, can_recover: false },
  } }).mockResolvedValueOnce({ data: { recovery_codes: codes, auth_upgrade_required: true } })
  vi.spyOn(authApi, 'login').mockResolvedValue({ mfa: prompt })
  let result!: Promise<void>
  act(() => { result = useAuth.getState().login(profile.email, 'test') })
  await user.click(await screen.findByRole('button', { name: 'Use a recovery code' }))
  await user.type(screen.getByLabelText('Recovery code'), sample)
  await user.click(screen.getByRole('button', { name: 'Check code' }))
  expect(create).not.toHaveBeenCalled()
  await user.click(await screen.findByRole('button', { name: 'Replace passkeys' }))
  await screen.findByText(codes[0])
  expect(useAuth.getState().isUpgrading).toBe(false)
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await user.click(screen.getByLabelText(/saved these codes/))
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  await result
  expect(useAuth.getState().isUpgrading).toBe(true)
  expect(screen.queryByText(codes[0])).toBeNull()
  expect(JSON.stringify(localStorage)).not.toContain(codes[0])
})

it('fetches settings on demand, restricts organization actions and requires fresh proof', async () => {
  const user = userEvent.setup()
  vi.mocked(api.get).mockResolvedValue({ data: settings })
  vi.mocked(proveAccount).mockRejectedValue(new Error('Check your Secret Key.'))
  render(<PasskeySettings email={profile.email} remembered />)
  expect(api.get).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Manage passkeys' }))
  await user.click(await screen.findByRole('button', { name: 'Add passkey' }))
  expect(screen.queryByRole('combobox')).toBeNull()
  await user.type(screen.getByLabelText('Current password'), 'sample')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('alert')
  expect(proveAccount).toHaveBeenCalledWith(profile.email, 'sample', 'mfa-add', '')
  expect(api.post).not.toHaveBeenCalled()
})

it('explains the secure address and keeps the last required key', async () => {
  const user = userEvent.setup()
  vi.mocked(api.get).mockResolvedValueOnce({ data: { ...settings, available: false } })
    .mockResolvedValue({ data: { ...settings, can_set_policy: true, policy: 'privileged', required: true, recovery_count: 8,
      passkeys: [{ id: 'a', name: 'Office', created_at: '2026-01-01T00:00:00Z' }] } })
  render(<PasskeySettings email={profile.email} remembered={false} />)
  await user.click(screen.getByRole('button', { name: 'Manage passkeys' }))
  expect(await screen.findByText(/HTTPS/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Add passkey' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Close passkeys' }))
  await user.click(screen.getByRole('button', { name: 'Manage passkeys' }))
  expect(await screen.findByRole('combobox')).toHaveValue('privileged')
  expect(screen.getByRole('button', { name: 'Remove Office' })).toBeDisabled()
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
})
