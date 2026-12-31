// What Enter opens: the highlight must be on what was searched for, not on what was there first.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { metricsApi, type UserMe } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { CommandPalette } from './CommandPalette'
import { useCommandPalette } from './useCommandPalette'

const { navigate } = vi.hoisted(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
  return { navigate: vi.fn() }
})
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }))

const person: UserMe = {
  id: 'user-1', email: 'person@example.com', name: 'Example Person', role: 'viewer', tenant_id: 'org-1', auth_version: 1,
}
const device = (id: string, hostname: string) => ({
  id, hostname, ip_address: '192.0.2.1', tenant_id: 'org-1', tenant_name: 'Example', device_type: 'routeros', status: 'online',
})
type Answer = Awaited<ReturnType<typeof metricsApi.workspace>>
let answer: (...devices: ReturnType<typeof device>[]) => Promise<void>
let fail: () => Promise<void>
let lookup: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  navigate.mockClear()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Element.prototype.scrollIntoView = vi.fn()
  useAuth.setState({ user: person, isAuthenticated: true, isLoading: false })
  lookup = vi.spyOn(metricsApi, 'workspace').mockImplementation(() => new Promise<Answer>((resolve, reject) => {
    answer = async (...items) => {
      await act(async () => resolve({ directory: { items } } as unknown as Answer))
      await screen.findByRole('option', { name: new RegExp(`^${items[0].hostname}`) })
    }
    fail = async () => {
      await act(async () => reject(new Error('offline')))
      await act(() => new Promise(done => setTimeout(done, 20)))
    }
  }))
  useCommandPalette.setState({ open: true })
  render(<QueryClientProvider client={new QueryClient()}><CommandPalette /></QueryClientProvider>)
})
afterEach(() => {
  cleanup()
  useCommandPalette.setState({ open: false })
  useAuth.setState(useAuth.getInitialState())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const type = async (text: string) => {
  await userEvent.type(screen.getByRole('combobox'), text)
  await waitFor(() => expect(lookup).toHaveBeenCalled())
}
const highlighted = () => screen.getAllByRole('option', { selected: true }).map(o => o.textContent)

it('moves the highlight to the first device when the devices arrive', async () => {
  await type('har')
  await answer(device('d1', 'harbor-core'), device('d2', 'harbor-ap'))
  expect(highlighted()).toEqual([expect.stringContaining('harbor-core')])
  expect(screen.getAllByRole('option')[0]).toHaveTextContent('harbor-core')
  await userEvent.keyboard('{Enter}')
  expect(navigate).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    params: { tenantId: 'org-1', deviceId: 'd1' },
  }))
})

it('opens nothing on Enter while the devices are still being looked up', async () => {
  await userEvent.type(screen.getByRole('combobox'), 'har{Enter}')
  expect(navigate).not.toHaveBeenCalled()
  await waitFor(() => expect(lookup).toHaveBeenCalled())
  await userEvent.keyboard('{Enter}')
  expect(navigate).not.toHaveBeenCalled()
})

it('keeps a page whose name was typed, before and after the devices arrive', async () => {
  await type('map')
  await answer(device('d1', 'map-north'))
  expect(highlighted()).toEqual([expect.stringMatching(/^Map/)])
  await userEvent.keyboard('{Enter}')
  expect(navigate).toHaveBeenCalledExactlyOnceWith({ to: '/map' })
})

it('opens a page whose name was typed without waiting for the devices', async () => {
  await userEvent.type(screen.getByRole('combobox'), 'map{Enter}')
  expect(navigate).toHaveBeenCalledExactlyOnceWith({ to: '/map' })
})

it('leaves the highlight where the person moved it', async () => {
  await type('con')
  await userEvent.keyboard('{ArrowDown}')
  const chosen = highlighted()
  expect(chosen).toHaveLength(1)
  await answer(device('d1', 'concord'))
  expect(highlighted()).toEqual(chosen)
  await userEvent.keyboard('{Enter}')
  expect(navigate).toHaveBeenCalledOnce()
})

it('still opens the highlighted page when the device lookup fails', async () => {
  await type('har')
  await fail()
  await userEvent.keyboard('{Enter}')
  expect(navigate).toHaveBeenCalledExactlyOnceWith({ to: '/checks' })
})
