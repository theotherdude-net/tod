import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { formatDateTime, relativeTime } from '@/lib/utils'
import { ConfigTab } from '@/components/config/ConfigTab'

const loadViewer = vi.hoisted(() => vi.fn())
const state = vi.hoisted(() => ({
  role: 'operator',
  list: vi.fn(),
  backup: vi.fn(),
  checkpoint: vi.fn(),
}))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: state.role } }),
  canWrite: (user: { role: string }) => user.role !== 'viewer',
}))

vi.mock('@/lib/api', () => ({
  configApi: {
    listBackups: state.list,
    triggerBackup: state.backup,
    createCheckpoint: state.checkpoint,
  },
}))
const history = [
      { id: 'a', commit_sha: 'aaaaaaa', created_at: '2026-01-01', trigger_type: 'manual', encryption_tier: null, available_files: ['export.rsc'] },
      { id: 'b', commit_sha: 'bbbbbbb', created_at: '2026-01-02', trigger_type: 'manual', encryption_tier: 2, available_files: ['export.rsc', 'backup.bin'] },
      { id: 'c', commit_sha: 'ccccccc', created_at: '2025-12-30', trigger_type: 'manual', available_files: [] },
      { id: 'd', commit_sha: 'ddddddd', created_at: '2025-12-29', trigger_type: 'manual', available_files: ['backup.bin'] },
]
const show = () => render(<ConfigTab tenantId="tenant" deviceId="device" deviceHostname="router" />)
beforeEach(() => {
  state.role = 'operator'
  state.list.mockReset().mockResolvedValue(history)
  state.backup.mockReset().mockResolvedValue({})
  state.checkpoint.mockReset().mockResolvedValue({})
})

vi.mock('@/components/config/ConfigDiffViewer', () => {
  loadViewer()
  return {
    ConfigDiffViewer: (props: Record<string, unknown>) => <pre data-testid="diff">{JSON.stringify(props)}</pre>,
  }
})

it('loads the viewer only on compare and preserves selection order and encryption metadata', async () => {
  render(<ConfigTab tenantId="tenant" deviceId="device" deviceHostname="router" />)
  fireEvent.click(await screen.findByText('bbbbbbb'))
  fireEvent.click(screen.getByText('aaaaaaa'))
  expect(loadViewer).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Compare selected' }))
  const viewer = await screen.findByTestId('diff')
  expect(loadViewer).toHaveBeenCalledOnce()
  expect(JSON.parse(viewer.textContent!)).toEqual({
    tenantId: 'tenant', deviceId: 'device', oldSha: 'bbbbbbb', newSha: 'aaaaaaa',
    oldDate: '2026-01-02', newDate: '2026-01-01', isEncrypted: true,
  })
  fireEvent.click(screen.getByText('aaaaaaa'))
  expect(screen.queryByTestId('diff')).toBeNull()
})

it('keeps missing history visible and enables only actions backed by files', async () => {
  render(<ConfigTab tenantId="tenant" deviceId="device" deviceHostname="router" />)
  expect(await screen.findByText('Files are not in backup storage.')).toBeVisible()
  expect(
    screen.getByText('Export is not in backup storage: this backup cannot be compared or restored.'),
  ).toBeVisible()
  expect(screen.queryByRole('button', { name: /^Download .* for ccccccc/ })).toBeNull()
  for (const sha of ['ccccccc', 'ddddddd']) {
    expect(screen.getByRole('button', { name: `Select ${sha} for comparison` })).toBeDisabled()
    expect(screen.queryByRole('button', { name: `Restore ${sha}` })).toBeNull()
  }
  expect(screen.getAllByRole('button', { name: /^Download/ })).toHaveLength(4)
  expect(screen.getByRole('button', { name: 'Download backup.bin for ddddddd' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Download export.rsc for aaaaaaa' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Restore aaaaaaa' })).toBeEnabled()
})

const headed = (at: string, protection: string) =>
  `Last successful backup ${formatDateTime(at)} · ${relativeTime(at)} · ${protection}`

it('leads with the last successful backup, its age and whether it is encrypted', async () => {
  show()
  expect(await screen.findByText(headed('2026-01-02', 'Encrypted'))).toBeVisible()
})

it('says a newest backup with no stored tier is not encrypted, and says never when there is none', async () => {
  state.list.mockResolvedValue(history.filter((b) => b.id !== 'b'))
  const first = show()
  expect(await screen.findByText(headed('2026-01-01', 'Not encrypted'))).toBeVisible()
  first.unmount()

  state.list.mockResolvedValue([])
  show()
  expect(await screen.findByText('Never backed up')).toBeVisible()
  expect(screen.queryByText(/Last successful backup/)).toBeNull()
})

it('says nothing about the last backup while history loads or when it cannot be read', async () => {
  state.list.mockRejectedValue(new Error('unavailable'))
  show()
  expect(screen.queryByText(/Never backed up|Last successful/)).toBeNull()
  expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load backup history.')
  expect(screen.queryByText(/Never backed up|Last successful/)).toBeNull()
})

it('backs up from one button and saves a checkpoint from its menu with the keyboard alone', async () => {
  const user = userEvent.setup()
  show()
  const primary = await screen.findByRole('button', { name: 'Back up now' })
  expect(screen.queryByText(/checkpoint/i)).toBeNull()
  primary.focus()
  await user.keyboard('{Enter}')
  await waitFor(() => expect(state.backup).toHaveBeenCalledWith('tenant', 'device'))
  await user.tab()
  expect(document.activeElement).toHaveAccessibleName('More backup actions')
  await user.keyboard('{Enter}')
  expect(await screen.findByRole('menuitem')).toHaveTextContent(
    'Save a checkpoint before changes',
  )
  await user.keyboard('{Enter}')
  await waitFor(() => expect(state.checkpoint).toHaveBeenCalledWith('tenant', 'device'))
  expect(state.backup).toHaveBeenCalledOnce()
})

it('marks a checkpoint by word and keeps the full revision and tier in details, closed', async () => {
  const sha = '0123456789abcdef0123456789abcdef01234567'
  state.list.mockResolvedValue([
    { ...history[1], id: 'k', commit_sha: sha, trigger_type: 'checkpoint' },
    history[0],
  ])
  show()
  expect(await screen.findByText('Checkpoint')).toBeVisible()
  expect(screen.getByText('0123456')).toBeVisible()
  const full = screen.getByText('Revision ' + sha)
  expect(full).not.toBeVisible()
  const details = full.closest('details')!
  expect(within(details).getByText('Encrypted (Tier 2)')).not.toBeVisible()
  fireEvent.click(within(details).getByText('Details'))
  expect(full).toBeVisible()
  expect(screen.getByText('Revision aaaaaaa').closest('details')).toHaveTextContent('Not encrypted')
})

it('shows a viewer the history and downloads and no action that writes', async () => {
  state.role = 'viewer'
  show()
  expect(await screen.findByText(headed('2026-01-02', 'Encrypted'))).toBeVisible()
  expect(screen.getAllByRole('button', { name: /^Download/ })).toHaveLength(4)
  expect(screen.getByRole('button', { name: 'Select aaaaaaa for comparison' })).toBeEnabled()
  for (const name of [/Back up now/, /More backup actions/, /^Restore/])
    expect(screen.queryByRole('button', { name })).toBeNull()

  state.list.mockResolvedValue([])
  show()
  expect(await screen.findByText('No backups yet.')).toBeVisible()
})

it('tells an operator with no backups how to make the first', async () => {
  state.list.mockResolvedValue([])
  show()
  expect(await screen.findByText('No backups yet. Use Back up now to make the first.')).toBeVisible()
})
