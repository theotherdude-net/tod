import { AxiosError } from 'axios'
import { afterEach, expect, it, vi } from 'vitest'
import { api, refreshSession } from '../api'
import { useAuth } from '../auth'

const original = api.defaults.adapter
const user = {
  id: 'fixture',
  role: 'viewer',
  name: 'Test',
  email: 'test@example.com',
  tenant_id: null,
  auth_version: 1,
}

afterEach(() => {
  api.defaults.adapter = original
  useAuth.setState(useAuth.getInitialState())
  vi.useRealTimers()
})

function respond(...statuses: number[]) {
  const paths: string[] = []
  api.defaults.adapter = async (config) => {
    paths.push(config.url!)
    const status = statuses.shift()
    if (status == null) throw new Error('Unexpected request')
    const response = { config, status, data: user, headers: {}, statusText: '' }
    if (status === 0) throw new AxiosError('Network error', 'ERR_NETWORK', config)
    if (status >= 400) throw new AxiosError('Request failed', undefined, config, {}, response)
    return response
  }
  return paths
}

it('refreshes once and verifies the profile before entering the app', async () => {
  const paths = respond(401, 200, 200)
  await useAuth.getState().checkAuth()
  expect(paths).toEqual(['/api/auth/me', '/api/auth/refresh', '/api/auth/me'])
  expect(useAuth.getState().user).toEqual(user)
})

it('allows sign-in after an expired session', async () => {
  respond(401, 401)
  await useAuth.getState().checkAuth()
  expect(useAuth.getState()).toMatchObject({ isAuthenticated: false, user: null, error: null })
})

it.each([0, 503])('retries a temporary profile failure (%i) once', async (status) => {
  vi.useFakeTimers()
  const paths = respond(status, 200)
  const check = useAuth.getState().checkAuth()
  await vi.runAllTimersAsync()
  await check
  expect(paths).toEqual(['/api/auth/me', '/api/auth/me'])
  expect(useAuth.getState().user).toEqual(user)
})

it.each([429, 503])(
  'keeps a failed refresh (%i) distinct from a rejected session',
  async (status) => {
    const paths = respond(401, status)
    useAuth.setState({ user, isAuthenticated: true })
    await useAuth.getState().checkAuth()
    expect(paths).toEqual(['/api/auth/me', '/api/auth/refresh'])
    expect(useAuth.getState()).toMatchObject({
      isLoading: false,
      user: null,
      isAuthenticated: false,
    })
    expect(useAuth.getState().error).toBeTruthy()
  },
)

it('stops after a second outage and lets the operator try again', async () => {
  vi.useFakeTimers()
  const paths = respond(502, 502, 200)
  const check = useAuth.getState().checkAuth()
  await vi.runAllTimersAsync()
  await check
  expect(paths).toHaveLength(2)
  expect(useAuth.getState().error).toBeTruthy()
  await useAuth.getState().checkAuth()
  expect(useAuth.getState()).toMatchObject({ user, error: null, isAuthenticated: true })
})

it('shares a pending refresh with the WinBox display', async () => {
  const paths = respond(200)
  await Promise.all([refreshSession(), refreshSession()])
  expect(paths).toEqual(['/api/auth/refresh'])
})
