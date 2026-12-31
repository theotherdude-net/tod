import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { checkWarning } from '@/test/warningDialog'
import { FirewallBasicsPanel } from '../simple-config/categories/FirewallBasicsPanel'
import { expect, it, vi } from 'vitest'
import { TorchTool } from '../config/TorchTool'
import { WifiSimplePanel } from '../simple-config/categories/WifiSimplePanel'
import { OIDTreeBrowser } from '../settings/OIDTreeBrowser'

const { execute, browse, addChange, applyChanges } = vi.hoisted(() => ({
  execute: vi.fn(), browse: vi.fn(), addChange: vi.fn(), applyChanges: vi.fn(),
}))
vi.mock('@/lib/configEditorApi', () => ({ configEditorApi: { execute } }))
vi.mock('@/hooks/useConfigPanel', () => ({
  useConfigBrowse: browse,
  useConfigPanel: () => ({ pendingChanges: [], applyMode: 'safe', addChange, applyChanges }),
}))

const props = { tenantId: 'tenant', deviceId: 'router', active: true }

it('announces the warning and stages a confirmed address removal without sending it', async () => {
  const user = userEvent.setup()
  const address = { '.id': '*2', list: 'Office', address: '192.0.2.18' }
  browse.mockImplementation((_org, _device, path) => ({
    entries: path === '/ip/firewall/address-list' ? [address] : [],
  }))
  render(<FirewallBasicsPanel {...props} />)
  const opener = screen.getByRole('button', { name: 'Remove from list' })
  await checkWarning(opener, 'Remove Address?',
    'This will stage the removal of this address from the firewall list. The change takes effect when you apply.')
  expect(addChange).not.toHaveBeenCalled()
  await user.click(opener)
  const dialog = await screen.findByRole('dialog')
  await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
  expect(addChange).toHaveBeenCalledExactlyOnceWith({
    operation: 'remove', path: '/ip/firewall/address-list', entryId: '*2', properties: {},
    description: 'Remove 192.0.2.18 from list "Office"',
  })
  expect(applyChanges).not.toHaveBeenCalled()
})

it('keeps a Wi-Fi draft when refresh discovers another radio', () => {
  const radio = { '.id': '*1', 'configuration.ssid': 'Office' }
  browse.mockReturnValue({ entries: [radio] })
  const page = render(<WifiSimplePanel {...props} />)
  fireEvent.change(screen.getByDisplayValue('Office'), { target: { value: 'Draft' } })
  browse.mockReturnValue({ entries: [radio, { '.id': '*2', ssid: 'Guest' }] })
  page.rerender(<WifiSimplePanel {...props} />)
  expect(screen.getByDisplayValue('Draft')).toBeVisible()
  expect(screen.getByDisplayValue('Guest')).toBeVisible()
})

it('refreshes Torch after five seconds and stops on request', async () => {
  vi.useFakeTimers()
  try {
    browse.mockReturnValue({ entries: [] })
    execute.mockResolvedValue({ success: true, data: [] })
    render(<QueryClientProvider client={new QueryClient()}><TorchTool {...props} /></QueryClientProvider>)
    const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
    fireEvent.click(screen.getByText('Auto Refresh'))
    await advance(4900)
    expect(execute).toHaveBeenCalledTimes(1)
    await advance(200)
    expect(execute).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByText('Stop Auto'))
    await advance(6000)
    expect(execute).toHaveBeenCalledTimes(2)
  } finally {
    vi.useRealTimers()
  }
})

it('updates the OID count as the filter changes', () => {
  const nodes = [{ oid: '1', name: 'first' }, { oid: '2', name: 'second' }]
  render(<OIDTreeBrowser nodes={nodes} selectedOids={new Set()} onToggleOid={vi.fn()} />)
  expect(screen.getByText('2 of 2 nodes')).toBeVisible()
  fireEvent.change(screen.getByPlaceholderText(/Filter by name/), { target: { value: 'second' } })
  expect(screen.getByText('1 of 2 nodes')).toBeVisible()
})
