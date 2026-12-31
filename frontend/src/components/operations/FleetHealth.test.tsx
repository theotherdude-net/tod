import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AxiosError } from 'axios'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { formatDateTime } from '@/lib/utils'
import { overnight } from './data'
import { FleetHealth } from './FleetHealth'

const state = vi.hoisted(() => ({
  role: 'tenant_admin',
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn() },
}))
vi.mock('sonner', () => ({ toast: state.toast }))
vi.mock('@/lib/api', () => ({ api: state, configHistoryApi: { getSnapshot: vi.fn() } }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: state.role, tenant_id: 'test' } }),
  isTenantAdmin: () => state.role !== 'viewer',
  isSuperAdmin: () => state.role === 'super_admin',
}))
vi.mock('@/lib/store', () => ({ useUIStore: () => null }))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: string }) => <span>{children}</span>,
}))
function show() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FleetHealth />
    </QueryClientProvider>,
  )
}
const device = {
  id: 'a',
  hostname: 'Relay',
  device_type: 'routeros',
  coverage: 'Stale metrics',
  backup: 'Overdue',
  drift: 'Changed',
  encryption_tier: 2,
  enabled: true,
  cron: '0 2 * * *',
}
const asOf = '2026-03-10T09:30:00Z'
const base = '/api/tenants/test/operations'
type Counts = { id: string; changes: number; backups: number }[]
/** Answer the fleet read and the counts read; `counts` may be a request that fails or never ends. */
function serve(devices: object[], counts: Counts | (() => Promise<never>), incidents: object[] = []) {
  state.get.mockReset().mockImplementation((url: string) =>
    url === base
      ? Promise.resolve({ data: { devices, incidents, as_of: asOf } })
      : typeof counts === 'function'
        ? counts()
        : Promise.resolve({ data: { devices: counts } }),
  )
}
async function backups() {
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Backup health' }))
  return screen.getByRole('table')
}
const rowOf = (name: string) => screen.getByText(name).closest('tr')!
const states = [
  ['Never backed up', 'Never backed up'],
  ['Overdue', 'Overdue'],
  ['Failed', 'Failed'],
  ['Verification failed', 'File check failed'],
  ['Disabled', 'Disabled'],
  ['Current', 'Current'],
]
beforeEach(() => {
  state.role = 'tenant_admin'
  serve([device, { ...device, id: 'b', hostname: 'Switch', device_type: 'snmp' }], [], [
    { root: 'a', members: ['a', 'b'] },
  ])
  state.post.mockReset().mockResolvedValue({ data: [] })
})
it('requires an administrator and explicit organization selection', () => {
  state.role = 'viewer'
  show()
  expect(screen.getByRole('alert')).toHaveTextContent('administrator')
  state.role = 'super_admin'
  show()
  expect(screen.getByText(/Select an organization/)).toBeInTheDocument()
  expect(state.get).not.toHaveBeenCalled()
})
it('asks for the entire probable incident and excludes SNMP from backup actions', async () => {
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Timeline' }))
  await screen.findByText('No recorded activity.')
  expect(state.post).toHaveBeenCalledWith(
    '/api/tenants/test/operations/timeline',
    { devices: ['a', 'b'] },
    expect.anything(),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  fireEvent.click(screen.getByRole('button', { name: 'Backup health' }))
  expect(screen.getByText('Overdue')).toBeInTheDocument()
  expect(screen.queryByText('Switch')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Check files' }))
  await waitFor(() =>
    expect(state.post).toHaveBeenCalledWith('/api/tenants/test/operations/a/verify'),
  )
})

it('leads the backup view with a count for each state, and each count filters', async () => {
  // Given out of order, with two overdue, to show the counts and the order are worked out.
  const fleet = [...states, ['Overdue', '']].reverse().map(([backup], i) => ({
    ...device,
    id: 'd' + i,
    hostname: 'Router ' + i,
    backup,
    backup_at: backup === 'Never backed up' ? null : '2026-03-09T02:00:00Z',
  }))
  serve([...fleet, { ...device, id: 'snmp', hostname: 'Switch', device_type: 'snmp' }], [])
  const table = await backups()
  const filters = within(screen.getByRole('group', { name: 'Backup states' }))
  expect(filters.getAllByRole('button').map((b) => b.textContent)).toEqual(
    states.map(([state, word]) => word + (state === 'Overdue' ? ' 2' : ' 1')),
  )
  // Rows that need action come first, in the order of the counts; Current is last.
  const shown = () =>
    within(table)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell')[1].textContent)
  expect(shown()).toEqual([
    'Never backed up',
    'Overdue',
    'Overdue',
    expect.stringMatching(/^Failed/),
    'File check failed',
    'Disabled',
    'Current',
  ])
  for (const [, word] of states) {
    const filter = filters.getByRole('button', { name: new RegExp('^' + word) })
    fireEvent.click(filter)
    expect(filter).toHaveAttribute('aria-pressed', 'true')
    expect(shown().every((text) => text!.startsWith(word))).toBe(true)
    expect(shown()).toHaveLength(word === 'Overdue' ? 2 : 1)
    fireEvent.click(filter)
    expect(filter).toHaveAttribute('aria-pressed', 'false')
  }
  expect(shown()).toHaveLength(7)
  expect(screen.queryByText('Switch')).not.toBeInTheDocument()
})

it('keeps the capture and the file check apart and never calls a backup verified', async () => {
  const captured = { ...device, backup: 'Current', backup_at: '2026-03-09T02:00:00Z' }
  serve(
    [
      { ...captured, id: 'a', hostname: 'Unchecked', verified_at: null },
      { ...captured, id: 'b', hostname: 'Checked', verified_at: '2026-03-09T03:00:00Z' },
      { ...captured, id: 'c', hostname: 'Unreadable', backup: 'Verification failed' },
      { ...captured, id: 'd', hostname: 'Older', encryption_tier: 1 },
      {
        ...device,
        id: 'e',
        hostname: 'Empty',
        backup: 'Never backed up',
        backup_at: null,
        encryption_tier: null,
      },
      {
        ...captured,
        id: 'f',
        hostname: 'Broken',
        backup: 'Failed',
        backup_failed_at: '2026-03-10T02:00:00Z',
      },
    ],
    [],
  )
  const table = await backups()
  const headers = within(table)
    .getAllByRole('columnheader')
    .map((h) => h.textContent)
  expect(headers.slice(0, 5)).toEqual(['Device', 'Backup', 'Captured', 'Files checked', 'Schedule'])
  const cells = (name: string) =>
    within(rowOf(name))
      .getAllByRole('cell')
      .map((cell) => cell.textContent)
  const time = formatDateTime('2026-03-09T02:00:00Z')
  expect(cells('Unchecked')[2]).toContain(time)
  expect(cells('Unchecked')[3]).toBe('Not checkedCheck files')
  expect(cells('Checked')[3]).toBe('Checked ' + formatDateTime('2026-03-09T03:00:00Z') + 'Check files')
  expect(cells('Unreadable')[1]).toBe('File check failed')
  expect(cells('Unreadable')[3]).toBe('File check failedCheck files')
  expect(cells('Older')[3]).toBe('Cannot be checkedThis backup is not Transit-protected.')
  expect(within(rowOf('Older')).queryByRole('button', { name: 'Check files' })).toBeNull()
  expect(cells('Empty').slice(2, 4)).toEqual(['Never', 'No backup'])
  expect(cells('Broken')[1]).toBe('FailedAttempt ' + formatDateTime('2026-03-10T02:00:00Z'))
  expect(cells('Broken')[2]).toContain(time)
  // Capture and check share no cell, and the view claims nothing about restoring.
  expect(document.body.textContent).not.toMatch(/verif|restor/i)

  state.post.mockRejectedValueOnce(new Error('refused'))
  fireEvent.click(within(rowOf('Checked')).getByRole('button', { name: 'Check files' }))
  await waitFor(() =>
    expect(state.toast.error).toHaveBeenCalledWith(
      'File check failed. Check OpenBao and backup storage.',
    ),
  )
})

it('counts changes and backups since 18:00 the previous day, without a request per device', async () => {
  const since = overnight(new Date(asOf))
  const routers = Array.from({ length: 1000 }, (_, i) => ({
    ...device,
    id: 'r' + i,
    hostname: 'Router ' + i,
    backup: 'Current',
  }))
  serve(routers, [
    { id: 'r0', changes: 3, backups: 1 },
    { id: 'r1', changes: 0, backups: 2 },
    { id: 'r2', changes: 1, backups: 0 },
  ])
  show()
  const view = await screen.findByRole('button', { name: 'Backup health' })
  // Nothing is counted until the view that shows the counts is opened.
  expect(state.get).toHaveBeenCalledOnce()
  fireEvent.click(view)
  const table = document.querySelector('table')!
  const body = table.querySelector('tbody')!
  const activity = (row: number) => body.rows[row].cells[5].textContent
  await waitFor(() => expect(activity(0)).toBe('3 changes · 1 backupTimeline'))
  expect(activity(1)).toBe('No changes · 2 backupsTimeline')
  expect(activity(2)).toBe('1 change · No backupsTimeline')
  expect(table.querySelectorAll('th')[5]).toHaveTextContent(
    'Since ' + formatDateTime(since.getTime()),
  )
  // Fifty of the thousand are drawn. The others are found by name.
  expect(body.rows).toHaveLength(50)
  expect(screen.getByText(/Showing 50 of 1,000/)).toBeInTheDocument()
  expect(state.get.mock.calls.map(([url, options]) => [url, options.params])).toEqual([
    [base, { minutes: 10 }],
    [base + '/activity', { since: since.toISOString() }],
  ])
  const find = screen.getByLabelText('Find a device')
  fireEvent.change(find, { target: { value: 'Router 999' } })
  expect(body.rows).toHaveLength(1)
  expect(body.rows[0].cells[0].textContent).toContain('Router 999')
  expect(activity(0)).toBe('No changes · No backupsTimeline')
  fireEvent.change(find, { target: { value: '' } })
  fireEvent.click(body.rows[0].cells[5].querySelector('button')!)
  await screen.findByText('No recorded activity.')
  expect(state.post).toHaveBeenCalledWith(base + '/timeline', { devices: ['r0'] }, expect.anything())
})

const counted = () => within(rowOf('Relay')).getAllByRole('cell')[5].textContent
it('says the counts are on their way while they load', async () => {
  serve([{ ...device, backup: 'Current' }], () => new Promise<never>(() => {}))
  await backups()
  expect(counted()).toBe('Counting…Timeline')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('says the counts are not known when they cannot be read, and Refresh asks again', async () => {
  serve([{ ...device, backup: 'Current' }], () => Promise.reject(new Error('unavailable')))
  await backups()
  await waitFor(() => expect(counted()).toBe('Not countedTimeline'))
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Changes and backups since ' +
      formatDateTime(overnight(new Date(asOf)).getTime()) +
      ' could not be counted. Backup states are not affected.',
  )
  expect(screen.queryByText(/No changes/)).not.toBeInTheDocument()

  serve([{ ...device, backup: 'Current' }], [{ id: 'a', changes: 2, backups: 0 }])
  fireEvent.click(screen.getByRole('button', { name: /Refresh/ }))
  await waitFor(() => expect(counted()).toBe('2 changes · No backupsTimeline'))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('says when the organization has no RouterOS device', async () => {
  serve([{ ...device, device_type: 'snmp' }], [])
  await backups()
  expect(screen.getByText('No RouterOS devices in this organization.')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Find a device'), { target: { value: 'x' } })
  expect(screen.getByText('No RouterOS devices in this organization.')).toBeInTheDocument()
})

it('reaches each filter and each row action in order with the keyboard alone', async () => {
  serve([{ ...device, backup: 'Overdue', backup_at: '2026-03-09T02:00:00Z' }], [])
  const user = userEvent.setup()
  await backups()
  screen.getByRole('button', { name: 'Dependencies' }).focus()
  const stops = []
  for (let i = 0; i < 10; i++) {
    await user.tab()
    const at = document.activeElement!
    stops.push(at.textContent || at.getAttribute('aria-label') || at.getAttribute('type'))
  }
  expect(stops).toEqual([
    ...states.map(([state, word]) => word + (state === 'Overdue' ? ' 1' : ' 0')),
    'Find a device',
    'checkbox',
    'Check files',
    'Timeline',
  ])
  await user.keyboard('{Enter}')
  await screen.findByText('No recorded activity.')
})

const refusal = (detail: string) => new AxiosError('x', undefined, undefined, undefined, { status: 409, data: { detail } } as never)

it('gives the reason the page did not load, and keeps what it had when a refresh fails', async () => {
  state.get.mockReset().mockRejectedValueOnce(refusal('The database is restarting'))
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Fleet health')
  serve([device], [])
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Monitoring coverage' }))
  expect(screen.getByText('Relay')).toBeInTheDocument()
  state.get.mockReset().mockRejectedValue(refusal('The database is restarting'))
  fireEvent.click(screen.getByRole('button', { name: /Refresh/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.getByText('Relay')).toBeInTheDocument()
})

it('gives the reason an upstream device was refused', async () => {
  serve([device, { ...device, id: 'b', hostname: 'Core' }], [])
  state.put.mockReset().mockRejectedValue(refusal('This upstream assignment would create a loop'))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Dependencies' }))
  fireEvent.click(within(rowOf('Relay')).getByRole('button', { name: 'Edit upstream' }))
  fireEvent.change(screen.getByLabelText('Upstream device'), { target: { value: 'b' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save dependency' }))
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('would create a loop')
})
