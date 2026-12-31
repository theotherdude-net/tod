import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { WinBoxDisplay } from '../RemoteWinBoxButton'

const frame = () => screen.getByTitle('Remote WinBox Session') as HTMLIFrameElement
const advance = () => act(() => vi.advanceTimersByTimeAsync(30000))
function desktopReady(current: HTMLIFrameElement) {
  const doc = current.contentDocument!
  doc.open()
  doc.write('<body><textarea id="pasteboard"></textarea></body>')
  doc.close()
  Object.assign(current.contentWindow!, { client: { id_to_window: { 1: {} } } })
  fireEvent.load(current)
}

function start() {
  vi.useFakeTimers()
  render(<WinBoxDisplay src="/test/xpra/index.html" expanded />)
  return vi.spyOn(api, 'post')
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('refreshes once, reloads the same display and offers a manual retry', async () => {
  const post = start().mockResolvedValue({})
  const initial = frame()
  await advance()
  expect(post).toHaveBeenCalledWith('/api/auth/refresh', undefined, { timeout: 15000 })
  const retry = frame()
  expect(retry).not.toBe(initial)
  expect(retry.src).toBe(initial.src)
  await advance()
  fireEvent.click(screen.getByText('Reconnect'))
  expect(frame()).not.toBe(retry)
  expect(post).toHaveBeenCalledTimes(1)
})

it('keeps a connected desktop even if the refresh finishes late', async () => {
  let finish!: () => void
  const pending = new Promise<void>((resolve) => { finish = resolve })
  const post = start().mockImplementation(() => pending)
  const current = frame()
  await advance()
  desktopReady(current)
  finish()
  await advance()
  expect(frame()).toBe(current)
  expect(post).toHaveBeenCalledTimes(1)
  expect(screen.queryByText('Reconnect')).toBeNull()
})

it('lets the operator retry on refresh failure and cancels on close', async () => {
  const post = start().mockRejectedValue(new Error('Offline'))
  await advance()
  expect(screen.getByText('Reconnect')).toBeTruthy()
  cleanup()
  render(<WinBoxDisplay src="/test/xpra/index.html" expanded />).unmount()
  await advance()
  expect(post).toHaveBeenCalledTimes(1)
})

it('never refreshes an open desktop', async () => {
  const post = start()
  const current = frame()
  desktopReady(current)
  await advance()
  expect(post).not.toHaveBeenCalled()
  expect(frame()).toBe(current)
})
