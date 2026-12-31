// One button connects the way used last; the others are a click beside it.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { remoteWinboxApi, type RemoteWinBoxSession } from '@/lib/api'
import { Connect } from '@/components/fleet/Connect'

vi.mock('@/components/fleet/SSHTerminal', () => ({
  SSHTerminal: (p: { deviceName: string; onSessionClose: () => void }) => (
    <div role="region" aria-label={`SSH ${p.deviceName}`}><button onClick={p.onSessionClose}>End</button></div>
  ),
}))

const kept = new Map<string, string>()
const session = (status: string) => ({ session_id: 's1', status, expires_at: '2099-01-01T00:00:00Z' }) as unknown as RemoteWinBoxSession
beforeEach(() => {
  kept.clear()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: () => {},
  })
  vi.spyOn(remoteWinboxApi, 'list').mockResolvedValue([])
  vi.spyOn(remoteWinboxApi, 'create').mockResolvedValue(session('creating'))
  vi.spyOn(remoteWinboxApi, 'get').mockResolvedValue(session('creating'))
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

const show = (more = {}) => render(<Connect tenantId="t" deviceId="d" deviceName="Router" {...more} />)
const main = () => within(screen.getByRole('group', { name: 'Connect' })).getAllByRole('button')[0]
const choose = async (name: RegExp) => {
  await userEvent.click(screen.getByRole('button', { name: 'Other ways to connect' }))
  await userEvent.click(screen.getByRole('menuitem', { name }))
}

it('is WinBox at first and opens nothing until pressed', async () => {
  show()
  expect(main()).toHaveTextContent('WinBox')
  expect(remoteWinboxApi.list).not.toHaveBeenCalled()
  await userEvent.click(main())
  expect(await screen.findByText(/^Opening WinBox/)).toBeInTheDocument()
  await waitFor(() => expect(remoteWinboxApi.create).toHaveBeenCalledExactlyOnceWith('t', 'd'))
})

it('names every way in words, in the usual order', async () => {
  show()
  await userEvent.click(screen.getByRole('button', { name: 'Other ways to connect' }))
  expect(screen.getAllByRole('menuitem').map(i => i.textContent)).toEqual([
    'WinBoxOpens here in the browser', 'SSHA terminal in the browser',
  ])
})

it('connects with the way picked, and offers it first from then on', async () => {
  const first = show()
  await choose(/^SSH/)
  expect(await screen.findByRole('region', { name: 'SSH Router' })).toBeInTheDocument()
  expect(main()).toHaveTextContent('SSH')
  expect(kept.get('tod-connect-method')).toBe('ssh')
  await userEvent.click(screen.getByRole('button', { name: 'End' }))
  expect(screen.queryByRole('region')).toBeNull()
  first.unmount()
  show()
  expect(main()).toHaveTextContent('SSH')
})

it('does not offer the workstation WinBox app, including when it was used last', async () => {
  kept.set('tod-connect-method', 'winbox-desktop')
  show()
  expect(main()).toHaveTextContent('WinBox')
  await userEvent.click(screen.getByRole('button', { name: 'Other ways to connect' }))
  expect(screen.queryByRole('menuitem', { name: /WinBox app/ })).toBeNull()
})

it('takes up a session that is still open instead of asking for another', async () => {
  vi.mocked(remoteWinboxApi.list).mockResolvedValue([session('creating')])
  show()
  await userEvent.click(main())
  await screen.findByText(/^Opening WinBox/)
  await waitFor(() => expect(remoteWinboxApi.list).toHaveBeenCalled())
  await new Promise(r => setTimeout(r, 50))
  expect(remoteWinboxApi.create).not.toHaveBeenCalled()
})

it('says why WinBox did not open and can try again', async () => {
  vi.mocked(remoteWinboxApi.create).mockRejectedValueOnce({ response: { data: { detail: 'No free session' } } })
  show()
  await userEvent.click(main())
  expect(await screen.findByRole('alert')).toHaveTextContent('No free session')
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(remoteWinboxApi.create).toHaveBeenCalledTimes(2))
})

it('offers SSH alone to a router that has reported no version', () => {
  kept.set('tod-connect-method', 'winbox-browser')
  show({ winbox: false })
  expect(main()).toHaveTextContent('SSH')
  expect(screen.queryByRole('button', { name: 'Other ways to connect' })).toBeNull()
})

it('ignores a way it does not know', () => {
  kept.set('tod-connect-method', 'telnet')
  show()
  expect(main()).toHaveTextContent('WinBox')
})
