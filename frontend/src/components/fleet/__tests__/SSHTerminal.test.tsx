import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { remoteAccessApi } from '@/lib/api'
import { SSHTerminal } from '../SSHTerminal'

vi.mock('@/lib/api', () => ({ remoteAccessApi: { openSSH: vi.fn() } }))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    loadAddon() {}
    open() {}
    focus() {}
    onData() {}
    onResize() {}
    dispose() {}
    write() {}
  },
}))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it('preserves interrupted sessions for retry and dismisses a clean logout', async () => {
  const sockets: WebSocket[] = []
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('WebSocket', class {
    constructor() { sockets.push(this as unknown as WebSocket) }
    close() {}
  })
  vi.mocked(remoteAccessApi.openSSH).mockResolvedValue({ websocket_url: '/ssh' } as Awaited<ReturnType<typeof remoteAccessApi.openSSH>>)
  render(<SSHTerminal tenantId="t" deviceId="d" deviceName="Router" />)
  const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
  click('SSH')
  await waitFor(() => expect(sockets).toHaveLength(1))
  click('Expand SSH')
  act(() => sockets[0].onclose?.(new CloseEvent('close', { code: 1006 })))
  expect(screen.getByLabelText('Close SSH')).toBeTruthy()
  click('Reconnect')
  await waitFor(() => expect(sockets).toHaveLength(2))
  act(() => sockets[0].onclose?.(new CloseEvent('close', { code: 1000 })))
  expect(screen.getByLabelText('Restore SSH')).toBeTruthy()
  act(() => sockets[1].onclose?.(new CloseEvent('close', { code: 1000 })))
  expect(screen.getByRole('button', { name: 'SSH' })).toBeTruthy()
  expect(screen.queryByText('Reconnect')).toBeNull()
})
