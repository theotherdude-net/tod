import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ChangePreviewModal } from '@/components/config/ChangePreviewModal'
import { UnsentChanges } from '@/components/config/UnsentChanges'
import { Configure } from './Configure'
import { DeviceTabs } from './DeviceTabs'
import { ALL_SUBJECTS, deviceTabs, FORMER_ADDRESSES, JOBS, monitorTabs } from './deviceSections'

afterEach(cleanup)
const show = (section: string | null = null) => {
  const go = vi.fn()
  const view = render(<Configure section={section} onSection={go}><p>the panel</p></Configure>)
  return { go, ...view }
}

it('opens on the common jobs, then every subject once, and no panel', async () => {
  const { go } = show()
  expect(within(screen.getByRole('region', { name: 'Common jobs' })).getAllByRole('button')).toHaveLength(JOBS.length)
  const all = within(screen.getByRole('region', { name: 'Everything on this router' }))
  expect(all.getAllByRole('button')).toHaveLength(FORMER_ADDRESSES.length)
  expect(new Set(ALL_SUBJECTS.map((s) => s.id)).size).toBe(ALL_SUBJECTS.length)
  expect(screen.queryByText('the panel')).toBeNull()
  await userEvent.click(all.getByRole('button', { name: 'Mangle' }))
  expect(go).toHaveBeenCalledExactlyOnceWith('mangle')
})

it.each([
  ['vlan', 'Bridge VLANs'], ['pppoe', 'Connect to the internet'], ['nat', 'Forward a port'], ['speed limit', 'Queues'], ['reboot', 'System'],
])('finds a setting by the word a person would use: %s', async (word, label) => {
  show()
  await userEvent.type(screen.getByRole('searchbox', { name: 'Find a setting' }), word)
  expect(within(screen.getByRole('list', { name: 'Settings found' })).getByText(label)).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Common jobs' })).toBeNull()
})

it('opens the first setting found on Enter, and points to WinBox when there is none', async () => {
  const { go } = show()
  const box = screen.getByRole('searchbox', { name: 'Find a setting' })
  await userEvent.type(box, '{Enter}')
  expect(go).not.toHaveBeenCalled()
  await userEvent.type(box, 'mangle{Enter}')
  expect(go).toHaveBeenCalledExactlyOnceWith('mangle')
  await userEvent.type(box, 'zzz')
  expect(screen.getByRole('status')).toHaveTextContent('WinBox, at the top of the page, has every RouterOS menu.')
})

it('names an open subject, shows it and leads back, with the reader taken along', async () => {
  const { go, rerender } = show()
  rerender(<Configure section="dns" onSection={go}><p>the panel</p></Configure>)
  expect(screen.getByRole('heading', { level: 2, name: 'DNS' })).toHaveFocus()
  expect(screen.getByText('the panel')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'All settings' }))
  expect(go).toHaveBeenCalledWith(null)
})

it('offers a phone the same parts of a device as a wide screen, and a monitored device no configuration', async () => {
  const change = vi.fn()
  for (const [router, expected] of [[false, monitorTabs], [true, ['overview', 'health', 'traffic', 'alerts', 'details', 'wireless', 'stations', 'logs', 'configure']]] as const) {
    const { unmount } = render(<DeviceTabs sections={deviceTabs(router, router)} active="health" onChange={change} />)
    const menu = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Device section' })
    expect(menu.value).toBe('health')
    expect([...menu.options].map((o) => o.value)).toEqual(expected)
    expect(screen.getAllByTestId(/^tab-/).map((el) => el.dataset.testid!.slice(4))).toEqual(expected)
    await userEvent.selectOptions(menu, 'traffic')
    expect(change).toHaveBeenLastCalledWith('traffic')
    unmount()
  }
})

const change = (path: string) => ({ operation: 'set' as const, path, entryId: '*1', properties: { disabled: 'yes' }, description: 'Turn off ether3' })

it('draws no bar until something is changed, then says how much and offers both ways out', async () => {
  const review = vi.fn(), clearChanges = vi.fn()
  const { container, rerender } = render(<UnsentChanges panel={{ pendingChanges: [], isApplying: false, clearChanges }} onReview={review} />)
  expect(container).toBeEmptyDOMElement()
  rerender(<UnsentChanges panel={{ pendingChanges: [1, 2], isApplying: false, clearChanges }} onReview={review} />)
  expect(screen.getByRole('status')).toHaveTextContent('2 changes not sent yet')
  await userEvent.click(screen.getByRole('button', { name: 'Review and send' }))
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect([review.mock.calls.length, clearChanges.mock.calls.length]).toEqual([1, 1])
  rerender(<UnsentChanges panel={{ pendingChanges: [1], isApplying: true, clearChanges }} onReview={review} />)
  for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled()
})

it('shows what will be sent in words and as commands, promises no undo, and warns when access may be cut', async () => {
  const send = vi.fn()
  const props = { open: true, onOpenChange: vi.fn(), onConfirm: send, isApplying: false }
  const { rerender } = render(<ChangePreviewModal {...props} changes={[change('/interface/ethernet')]} />)
  const dialog = within(screen.getByRole('dialog', { name: 'Send 1 change to the router?' }))
  expect(dialog.getByText('Turn off ether3')).toBeInTheDocument()
  expect(dialog.getByText(/\/interface ?\/?ethernet/)).toHaveTextContent('disabled=yes')
  expect(dialog.getByText(/TOD does not undo them by itself/)).toBeInTheDocument()
  expect(dialog.getByRole('alert')).toHaveTextContent('interrupt management access')
  await userEvent.click(dialog.getByRole('button', { name: 'Send 1 change' }))
  expect(send).toHaveBeenCalledOnce()
  rerender(<ChangePreviewModal {...props} changes={[change('/ip/dns')]} />)
  expect(screen.queryByRole('alert')).toBeNull()
})
