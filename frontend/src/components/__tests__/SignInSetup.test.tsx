/**
 * Sign-in and the one-time account security setup, with the real session store
 * and a stand-in for the server.
 */
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError, type AxiosResponse } from 'axios'

import { Route } from '../../routes/login'
import { Readiness } from '../system-health/Readiness'
import { useAuth } from '@/lib/auth'
import { api, authApi } from '@/lib/api'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (options: object) => options,
  useNavigate: () => navigate,
  Link: ({ children }: { children: React.ReactNode }) => <a href="#">{children}</a>,
}))
vi.mock('@/lib/api', () => ({
  api: { get: vi.fn() },
  authApi: { login: vi.fn(), logout: vi.fn(), me: vi.fn(), srpInit: vi.fn(), registerSRP: vi.fn() },
}))
vi.mock('@/lib/crypto/keyStore', () => ({
  keyStore: { getSecretKey: vi.fn(async () => null), clearAll: vi.fn() },
}))

const LoginPage = (Route as unknown as { component: React.ComponentType }).component
const account = { email: 'new-person@example.com', password: 'fake-password-not-a-secret' }
const profile = {
  id: 'fixture', email: account.email, name: 'New Person', role: 'viewer', tenant_id: 'org',
  auth_version: 1,
}

async function typeCredentials() {
  const user = userEvent.setup()
  await user.type(screen.getByLabelText('Email'), account.email)
  await user.type(screen.getByLabelText('Password'), account.password)
  return user
}

beforeEach(() => {
  vi.clearAllMocks()
  useAuth.setState({ ...useAuth.getInitialState(), isLoading: false })
  vi.mocked(authApi.login).mockResolvedValue({
    access_token: 'fixture', token_type: 'bearer', auth_upgrade_required: true,
  })
  vi.mocked(authApi.logout).mockResolvedValue(undefined)
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('signs the person out when they cancel the security setup', async () => {
  render(<LoginPage />)
  const user = await typeCredentials()
  await user.click(screen.getByRole('button', { name: /first time signing in/i }))
  await user.click(screen.getByTestId('button-sign-in'))
  await screen.findByRole('heading', { name: 'Secure your account' })
  expect(authApi.logout).not.toHaveBeenCalled()

  await user.click(screen.getByRole('button', { name: 'Cancel' }))

  await waitFor(() => expect(authApi.logout).toHaveBeenCalledTimes(1))
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'Secure your account' })).toBeNull())
  expect(useAuth.getState()).toMatchObject({
    isAuthenticated: false, user: null, isUpgrading: false, pendingUpgradePassword: null,
  })
  expect(navigate).not.toHaveBeenCalled()
})

it('offers the first-time path plainly when this browser has no saved Secret Key', async () => {
  render(<LoginPage />)
  const user = await typeCredentials()
  await user.click(screen.getByTestId('button-sign-in'))

  // Nothing has been sent yet: the browser cannot know whether the account is new.
  expect(authApi.login).not.toHaveBeenCalled()
  expect(authApi.srpInit).not.toHaveBeenCalled()
  expect(await screen.findByText(/you do not have a Secret Key yet/i)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Set up this account' }))

  await screen.findByRole('heading', { name: 'Secure your account' })
  expect(authApi.login).toHaveBeenCalledWith(account)
  expect(authApi.srpInit).not.toHaveBeenCalled()
})

it('signs out a setup session found when the page loads', async () => {
  vi.mocked(authApi.me).mockResolvedValue({ ...profile, setup_required: true })

  await useAuth.getState().checkAuth()

  expect(authApi.logout).toHaveBeenCalledTimes(1)
  expect(useAuth.getState()).toMatchObject({ isAuthenticated: false, user: null, error: null })
})

it('keeps an ordinary session found when the page loads', async () => {
  vi.mocked(authApi.me).mockResolvedValue({ ...profile, setup_required: false })

  await useAuth.getState().checkAuth()

  expect(authApi.logout).not.toHaveBeenCalled()
  expect(useAuth.getState().isAuthenticated).toBe(true)
})

const passwordOnly = /Account security setup is unavailable without HTTPS/

it('says on a plain HTTP page that accounts are protected by password only', async () => {
  vi.stubGlobal('crypto', {})
  vi.mocked(authApi.login).mockResolvedValue({
    access_token: 'fixture', token_type: 'bearer', auth_upgrade_required: true,
  })
  vi.mocked(authApi.me).mockResolvedValue(profile)
  render(<LoginPage />)

  expect(screen.getByRole('note')).toHaveTextContent(
    'Account security setup is unavailable without HTTPS. On this address accounts are protected by password only.',
  )
  // Password sign-in is the only kind that can work here, so it is the one offered.
  const user = await typeCredentials()
  await user.click(screen.getByTestId('button-sign-in'))
  await waitFor(() => expect(authApi.login).toHaveBeenCalledWith(account))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/' }))
  expect(screen.queryByRole('heading', { name: 'Secure your account' })).toBeNull()
})

it('does not say so on a page that can run the setup', () => {
  render(<LoginPage />)
  expect(screen.queryByText(passwordOnly)).toBeNull()
})

it('shows what system health says about an install that is not HTTPS only', async () => {
  const notice = 'Account security setup is unavailable without HTTPS, and this install has a configured address that is not HTTPS.'
  vi.mocked(api.get).mockResolvedValue({
    data: { checks: [], passed: true, email_enabled: false, checked_at: '2026-01-01T00:00:00Z', notices: [notice] },
  })
  render(<QueryClientProvider client={new QueryClient()}><Readiness /></QueryClientProvider>)
  expect(await screen.findByText(notice)).toBeInTheDocument()
})

it('tells a person who is rate limited to wait, instead of a bare failure', async () => {
  // The reply the server's rate limiter sends: status 429 and no "detail" field.
  const reply = { status: 429, data: { error: 'Rate limit exceeded: 5 per 1 minute' } } as AxiosResponse
  vi.mocked(authApi.login).mockRejectedValue(new AxiosError('limited', '429', undefined, undefined, reply))
  render(<LoginPage />)
  const user = await typeCredentials()
  await user.click(screen.getByRole('button', { name: /first time signing in/i }))
  await user.click(screen.getByTestId('button-sign-in'))

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Too many sign-in attempts. Wait a minute and try again.',
  )
})
