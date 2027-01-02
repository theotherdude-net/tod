import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { Connect } from '@/components/fleet/Connect'
import { remoteWinboxApi, type RemoteWinBoxSession } from '@/lib/api'

const display = 'Remote WinBox Session'
const session = (id: string): RemoteWinBoxSession => ({
  session_id: id, status: 'active', idle_timeout_seconds: 900, max_lifetime_seconds: 3600,
  expires_at: '2099-01-01T00:00:00Z', max_expires_at: '2099-01-01T00:00:00Z',
})

const show = (cached: RemoteWinBoxSession[]) => {
  // Match the normal cache lifetime. A second open can still see data from the first.
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: false } } })
  client.setQueryData(['remote-winbox-sessions', 'org', 'router'], cached)
  const create = vi.spyOn(remoteWinboxApi, 'create').mockResolvedValue(session('new'))
  const close = vi.spyOn(remoteWinboxApi, 'delete').mockResolvedValue(undefined)
  render(
    <QueryClientProvider client={client}>
      <Connect tenantId="org" deviceId="router" deviceName="Router" />
    </QueryClientProvider>,
  )
  return { create, close }
}

const open = () => userEvent.click(screen.getByRole('button', { name: 'WinBox' }))
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('waits for a fresh list before resuming, including when the cache is empty', async () => {
  let finish!: (rows: RemoteWinBoxSession[]) => void
  const result = new Promise<RemoteWinBoxSession[]>((resolve) => { finish = resolve })
  const list = vi.spyOn(remoteWinboxApi, 'list').mockReturnValue(result)
  const { create } = show([])
  await open()
  expect(list).toHaveBeenCalledWith('org', 'router')
  expect(create).not.toHaveBeenCalled()
  expect(screen.queryByTitle(display)).toBeNull()
  finish([session('current')])
  expect(await screen.findByTitle(display)).toHaveAttribute('src', expect.stringContaining('/current/xpra/'))
  expect(create).not.toHaveBeenCalled()
})

it('does not reopen a closed session while the next listing is pending', async () => {
  let finish!: (rows: RemoteWinBoxSession[]) => void
  const result = new Promise<RemoteWinBoxSession[]>((resolve) => { finish = resolve })
  vi.spyOn(remoteWinboxApi, 'list').mockResolvedValueOnce([session('old')]).mockReturnValue(result)
  const { create, close } = show([session('old')])
  await open()
  expect(await screen.findByTitle(display)).toHaveAttribute('src', expect.stringContaining('/old/xpra/'))
  await userEvent.click(screen.getByTitle('Close session'))
  await waitFor(() => expect(close).toHaveBeenCalledWith('org', 'router', 'old'))
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  await open()
  expect(screen.queryByTitle(display)).toBeNull()
  expect(create).not.toHaveBeenCalled()
  finish([])
  expect(await screen.findByTitle(display)).toHaveAttribute('src', expect.stringContaining('/new/xpra/'))
  expect(create).toHaveBeenCalledTimes(1)
  expect(close).toHaveBeenCalledTimes(1)
})

it('retries only the listing when the server was unavailable', async () => {
  const list = vi.spyOn(remoteWinboxApi, 'list').mockRejectedValueOnce(new Error('Offline'))
    .mockResolvedValue([session('current')])
  const { create, close } = show([session('old')])
  await open()
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not check for an open WinBox session')
  expect(screen.queryByTitle(display)).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByTitle(display)).toHaveAttribute('src', expect.stringContaining('/current/xpra/'))
  expect(list).toHaveBeenCalledTimes(2)
  expect(create).not.toHaveBeenCalled()
  expect(close).not.toHaveBeenCalled()
})

it('keeps the same display and returns keyboard input to it after each resize', async () => {
  vi.spyOn(remoteWinboxApi, 'list').mockResolvedValue([session('current')])
  const { create } = show([])
  await open()
  const frame = await screen.findByTitle(display) as HTMLIFrameElement
  const doc = frame.contentDocument!
  doc.open()
  doc.write('<body><textarea id="pasteboard"></textarea></body>')
  doc.close()
  fireEvent.load(frame)
  for (const button of ['Minimize', 'Maximize']) {
    await userEvent.click(screen.getByTitle(button))
    expect(screen.getByTitle(display)).toBe(frame)
    expect(document.activeElement).toBe(frame)
    expect(doc.activeElement).toBe(doc.getElementById('pasteboard'))
  }
  expect(create).not.toHaveBeenCalled()
})
