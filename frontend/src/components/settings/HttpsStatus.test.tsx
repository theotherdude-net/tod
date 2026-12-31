import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { HttpsStatus } from './HttpsStatus'

const route = '/api/system-health/https'
const url = 'https://tod.example.org'
const ready = {
  data: { url, status: 'ready', expires: '2029-12-12T07:00:00+00:00' },
}

beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: { url } })
  vi.spyOn(api, 'post').mockResolvedValue(ready)
})
afterEach(() => vi.restoreAllMocks())

it('displays the saved address without probing and runs the test only by request', async () => {
  const user = userEvent.setup()
  const page = render(<HttpsStatus />)
  expect(await screen.findByText(url)).toBeVisible()
  expect(api.get).toHaveBeenCalledWith(route)
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
  await user.tab()
  const button = screen.getByRole('button', { name: 'Test HTTPS' })
  expect(button).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(await screen.findByText(/HTTPS is ready/)).toHaveTextContent('12 Dec 2029')
  expect(vi.mocked(api.post).mock.calls).toEqual([[route + '/test', undefined, { timeout: 10000 }]])
  page.unmount()
  render(<HttpsStatus />)
  expect(await screen.findByText(url)).toBeVisible()
  expect(screen.queryByText(/HTTPS is ready/)).toBeNull()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('never queues a click when offline or replays it on reconnect', async () => {
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  render(<HttpsStatus />)
  await userEvent.click(await screen.findByRole('button', { name: 'Test HTTPS' }))
  expect(await screen.findByText(/offline/i)).toBeVisible()
  online.mockReturnValue(true)
  window.dispatchEvent(new Event('online'))
  expect(api.post).not.toHaveBeenCalled()
})

it('prevents duplicate tests and allows a retry without showing raw transport details', async () => {
  let fail!: () => void
  vi.mocked(api.post).mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        fail = () => reject(new Error('private marker'))
      }),
  )
  render(<HttpsStatus />)
  await userEvent.click(await screen.findByRole('button', { name: 'Test HTTPS' }))
  expect(screen.getByRole('button')).toBeDisabled()
  fail()
  expect(await screen.findByText(/try again/i)).toBeVisible()
  expect(screen.queryByText(/private marker/)).toBeNull()
  await userEvent.click(screen.getByRole('button'))
  expect(await screen.findByText(/HTTPS is ready/)).toBeVisible()
})

it.each([
  ['unexpected', /reverse proxy/i],
  ['certificate', /certificate/i],
  ['unreachable', /DNS/i],
  ['timeout', /timed out/i],
  ['busy', /in progress/i],
  ['unconfigured', /setup/i],
] as const)('explains %s without server-supplied detail', async (status, message) => {
  vi.mocked(api.post).mockResolvedValue({
    data: { url, status, detail: 'private marker' },
  })
  render(<HttpsStatus />)
  await userEvent.click(await screen.findByRole('button', { name: 'Test HTTPS' }))
  expect(await screen.findByText(message)).toBeVisible()
  expect(screen.queryByText(/private marker/)).toBeNull()
})

it('distinguishes missing configuration from a failed read and makes no POST', async () => {
  vi.mocked(api.get)
    .mockResolvedValueOnce({ data: { url: null } })
    .mockRejectedValueOnce(new Error('private marker'))
  const page = render(<HttpsStatus />)
  expect(await screen.findByText(/setup/i)).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
  page.unmount()
  render(<HttpsStatus />)
  expect(await screen.findByText(/couldn’t read/i)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Test HTTPS' })).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})
