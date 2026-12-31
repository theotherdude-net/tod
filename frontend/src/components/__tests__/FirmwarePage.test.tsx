import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { act, render, screen, waitFor, within } from '@/test/test-utils'
import { groupsOf } from '@/lib/utils'
import { FirmwarePage } from '../firmware/FirmwarePage'

const at = vi.hoisted(() => ({ role: 'operator', confirm: vi.fn() }))
const calls = vi.hoisted(() => ({
  getFirmwareOverview: vi.fn(), getUpgradeJobs: vi.fn(), getUpgradeJob: vi.fn(), getRolloutStatus: vi.fn(),
  startUpgrade: vi.fn(), startMassUpgrade: vi.fn(), cancelUpgrade: vi.fn(), retryUpgrade: vi.fn(), abortRollout: vi.fn(),
}))
vi.mock('@/lib/firmwareApi', () => ({ firmwareApi: calls }))
vi.mock('@/lib/auth', async () => ({
  ...(await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')),
  useAuth: () => ({ user: { id: 'u', role: at.role, tenant_id: 'org' } }),
}))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  api: { post: async () => ({ data: [] }) },
  maintenanceApi: { list: async () => [] },
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <span>{children}</span> }))
vi.mock('@tanstack/react-router', async () => ({
  ...(await vi.importActual<typeof import('@tanstack/react-router')>('@tanstack/react-router')),
  Link: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
}))

const refusal = (detail: string) => new AxiosError('Request failed with status code 422', undefined, undefined, undefined,
  { status: 422, data: { detail } } as AxiosResponse)
const router = (id: string, version: string | null, latest: string | null, channel = 'stable', more = {}) => ({
  id, hostname: 'router-' + id, ip_address: '192.0.2.1', routeros_version: version, architecture: 'arm64', latest_version: latest,
  channel, is_up_to_date: version === latest && !!version, is_newer: false, serial_number: 'S' + id, firmware_version: null, model: 'RB5009', ...more,
})
function fleet(...devices: ReturnType<typeof router>[]) {
  const groups = groupsOf(devices, d => d.routeros_version ?? 'unknown')
  calls.getFirmwareOverview.mockResolvedValue({
    devices,
    version_groups: groups.map(own => ({ version: own[0].routeros_version ?? 'unknown', count: own.length, is_latest: own.every(d => d.is_up_to_date), devices: own })),
    summary: {
      total: devices.length, up_to_date: devices.filter(d => d.is_up_to_date).length,
      outdated: devices.filter(d => !d.is_up_to_date && d.latest_version && d.routeros_version).length,
      unknown: devices.filter(d => !d.latest_version || !d.routeros_version).length,
    },
  })
}
const job = (more = {}) => ({
  id: 'j', device_id: 'a', device_hostname: 'router-a', rollout_group_id: null, target_version: '7.24.5', architecture: 'arm64',
  channel: 'stable', status: 'scheduled', scheduled_at: '2030-01-01T00:00:00Z', started_at: null, completed_at: null,
  error_message: null, confirmed_major_upgrade: false, created_at: '2026-01-01T00:00:00Z', pre_upgrade_backup_sha: null, ...more,
})
const history = (...items: ReturnType<typeof job>[]) =>
  calls.getUpgradeJobs.mockResolvedValue({ items, total: items.length, page: 1, per_page: 50 })

beforeEach(() => {
  vi.clearAllMocks()
  at.role = 'operator'
  history()
})

describe('Firmware', () => {
  it('sends each router only the release of its own channel, and leaves out one it could not check', async () => {
    fleet(router('a', '7.24.1', '7.24.5'), router('b', '7.24.1', '7.22.3', 'long-term'), router('c', '7.24.1', null), router('d', '7.23', '7.24.5'))
    calls.startMassUpgrade.mockResolvedValue({ rollout_group_id: 'g', jobs: [] })
    calls.getRolloutStatus.mockResolvedValue({ total: 2, completed: 0, failed: 0, paused: 0, pending: 2, current_device: null, jobs: [] })
    const user = userEvent.setup()
    render(<FirmwarePage />)
    const row = (await screen.findByText('RouterOS 7.24.5')).closest('li')!
    await user.click(within(row).getByRole('button', { name: /Choose routers/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('checkbox', { name: 'Select all 2' }))
    await user.click(within(dialog).getByRole('button', { name: 'Review 2 routers' }))
    await user.type(await within(dialog).findByLabelText('Type 2 to confirm'), '2')
    const start = within(dialog).getByRole('button', { name: 'Upgrade 2 routers' })
    await waitFor(() => expect(start).toBeEnabled())
    await user.click(start)
    await waitFor(() => expect(calls.startMassUpgrade).toHaveBeenCalledWith('org',
      expect.objectContaining({ device_ids: ['a', 'd'], target_version: '7.24.5', channel: 'stable' })))
  })

  it('offers nothing to a router that is ahead of its channel, and says so', async () => {
    fleet(router('a', '7.25beta2', '7.24.5', 'stable', { is_up_to_date: true, is_newer: true }))
    const user = userEvent.setup()
    render(<FirmwarePage />)
    await user.click(await screen.findByRole('button', { name: /7\.25beta2/ }))
    expect(screen.getByText(/ahead of stable/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /upgrade|choose/i })).toBeNull()
  })

  it('lists versions as releases, newest first', async () => {
    fleet(router('a', '7.9', null), router('b', '7.10.2', null), router('c', null, null), router('d', '6.49', null))
    render(<FirmwarePage />)
    const running = await screen.findByRole('region', { name: 'Running now' })
    expect(within(running).getAllByRole('button').map(b => b.textContent!.split(' ')[0])).toEqual(['7.10.2', '7.9', '6.49', 'Version'])
  })

  it('does not claim an empty fleet is up to date', async () => {
    fleet()
    render(<FirmwarePage />)
    expect(await screen.findByText(/no RouterOS devices/)).toBeVisible()
    expect(screen.queryByText(/up to date/i)).toBeNull()
  })

  it('says when the versions did not load', async () => {
    calls.getFirmwareOverview.mockRejectedValueOnce(refusal('Version list unavailable'))
    render(<FirmwarePage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Version list unavailable')
    expect(screen.queryByText('0')).toBeNull()
  })

  it('gives the reason an upgrade was refused', async () => {
    fleet(router('a', '7.24.1', '7.24.5'))
    calls.startUpgrade.mockRejectedValue(refusal('Device architecture unknown'))
    const user = userEvent.setup()
    render(<FirmwarePage />)
    await user.click(await screen.findByRole('button', { name: /Choose routers/ }))
    await user.click(await screen.findByRole('checkbox', { name: /router-a/ }))
    await user.click(screen.getByRole('button', { name: 'Review 1 router' }))
    const start = await screen.findByRole('button', { name: 'Upgrade 1 router' })
    await waitFor(() => expect(start).toBeEnabled())
    await user.click(start)
    expect(await screen.findByRole('alert')).toHaveTextContent('Device architecture unknown')
  })

  it('cancels a scheduled upgrade', async () => {
    fleet(router('a', '7.24.1', '7.24.5'))
    history(job())
    calls.getUpgradeJob.mockResolvedValue(job())
    calls.cancelUpgrade.mockResolvedValue({ status: 'ok' })
    at.confirm.mockResolvedValue(true)
    const user = userEvent.setup()
    render(<FirmwarePage />)
    await user.click(await screen.findByRole('button', { name: /router-a.*Scheduled/ }))
    await user.click(await screen.findByRole('button', { name: 'Cancel this upgrade' }))
    expect(calls.cancelUpgrade).toHaveBeenCalledWith('org', 'j')
  })

  it('shows why an upgrade failed and can try it again', async () => {
    fleet(router('a', '7.24.1', '7.24.5'))
    const failed = job({ status: 'failed', error_message: 'Device did not reconnect within 10 minutes after reboot' })
    history(failed)
    calls.getUpgradeJob.mockResolvedValue(failed)
    calls.retryUpgrade.mockResolvedValue({ status: 'ok' })
    const user = userEvent.setup()
    render(<FirmwarePage />)
    await user.click(await screen.findByRole('button', { name: /router-a.*Failed/ }))
    expect(await screen.findByText(/did not reconnect within 10 minutes/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(calls.retryUpgrade).toHaveBeenCalledWith('org', 'j')
  })

  it('stops a rollout that has not started, and ignores news of other upgrades', async () => {
    fleet(router('a', '7.24.1', '7.24.5'))
    history(job({ rollout_group_id: 'g' }), job({ id: 'k', device_id: 'b', device_hostname: 'router-b', rollout_group_id: 'g' }))
    calls.getRolloutStatus.mockResolvedValue({ total: 2, completed: 0, failed: 0, paused: 0, pending: 2, current_device: null,
      jobs: [job(), job({ id: 'k', device_id: 'b', device_hostname: 'router-b' })] })
    calls.abortRollout.mockResolvedValue({ status: 'ok', aborted_count: 2 })
    at.confirm.mockResolvedValue(true)
    const user = userEvent.setup()
    render(<FirmwarePage />)
    await user.click(await screen.findByRole('button', { name: /router-a, router-b/ }))
    const stop = await screen.findByRole('button', { name: 'Stop the rest' })
    act(() => { window.dispatchEvent(new CustomEvent('firmware-progress', { detail: { job_id: 'other', stage: 'failed', message: 'Someone else failed' } })) })
    expect(screen.queryByText('Someone else failed')).toBeNull()
    await user.click(stop)
    expect(calls.abortRollout).toHaveBeenCalledWith('org', 'g')
  })
})
