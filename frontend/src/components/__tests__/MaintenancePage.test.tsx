import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { MaintenanceList } from '../maintenance/MaintenanceList'
import { MaintenanceForm } from '../maintenance/MaintenanceForm'

const calls = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), confirm: vi.fn(), devices: vi.fn() }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  maintenanceApi: calls,
  deviceGroupsApi: { list: async () => [] },
}))
vi.mock('@/lib/routerTargets', () => ({ deviceTargets: calls.devices }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: calls.confirm }))

const HOUR = 36e5
const win = (name: string, from: number, to: number, more = {}) => ({
  id: name, tenant_id: 'org', name, device_ids: [], start_at: new Date(Date.now() + from * HOUR).toISOString(),
  end_at: new Date(Date.now() + to * HOUR).toISOString(), suppress_alerts: true, notes: null, created_by: null, created_at: '', ...more,
})
const refusal = new AxiosError('Request failed with status code 422', undefined, undefined, undefined,
  { status: 422, data: { detail: 'The window must end after it starts' } } as AxiosResponse)

beforeEach(() => {
  vi.clearAllMocks()
  // Checkboxes inside a form measure themselves.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  calls.devices.mockResolvedValue([{ id: 'a', hostname: 'router-a', ip_address: '192.0.2.1', model: null, status: 'online' }])
})

describe('Maintenance', () => {
  it('puts what is happening first, then the soonest', async () => {
    calls.list.mockResolvedValue([win('Later', 50, 51), win('Soon', 2, 3), win('Now', -1, 1), win('Gone', -9, -8)])
    render(<MaintenanceList tenantId="org" />)
    await screen.findByText('Soon')
    expect(screen.getAllByRole('listitem').map(li => li.textContent!.match(/Later|Soon|Now|Gone/)![0])).toEqual(['Now', 'Soon', 'Later', 'Gone'])
  })

  it('does not pass off a failed read as having none', async () => {
    calls.list.mockRejectedValue(refusal)
    render(<MaintenanceList tenantId="org" />)
    expect(await screen.findByRole('alert')).toBeVisible()
    expect(screen.queryByText(/no maintenance/i)).toBeNull()
  })

  it('ends a running window now', async () => {
    calls.list.mockResolvedValue([win('Now', -1, 1)])
    calls.update.mockResolvedValue({})
    calls.confirm.mockResolvedValue(true)
    const user = userEvent.setup()
    render(<MaintenanceList tenantId="org" />)
    await user.click(await screen.findByRole('button', { name: 'End Now now' }))
    await waitFor(() => expect(calls.update).toHaveBeenCalled())
    const [, id, change] = calls.update.mock.lastCall!
    expect(id).toBe('Now')
    expect(Math.abs(Date.parse(change.end_at) - Date.now())).toBeLessThan(5000)
  })

  it('clears a note and shows why a change was refused', async () => {
    calls.update.mockRejectedValue(refusal)
    const user = userEvent.setup()
    render(<MaintenanceForm open tenantId="org" onOpenChange={vi.fn()} editWindow={win('Night', 1, 2, { notes: 'ticket 4' })} />)
    await user.clear(screen.getByLabelText('Notes'))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.update).toHaveBeenCalledWith('org', 'Night', expect.objectContaining({ notes: '' })))
    expect(await screen.findByRole('alert')).toHaveTextContent('must end after it starts')
  })

  it('refuses an end before the start where the person can see it', async () => {
    const user = userEvent.setup()
    render(<MaintenanceForm open tenantId="org" onOpenChange={vi.fn()} />)
    await user.type(screen.getByLabelText('Name'), 'Night')
    fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2030-01-02T10:00' } })
    fireEvent.change(screen.getByLabelText('End'), { target: { value: '2030-01-02T09:00' } })
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(screen.getByRole('alert')).toHaveTextContent(/end after it starts/i)
    expect(calls.create).not.toHaveBeenCalled()
  })

  it('starts from the devices already chosen', async () => {
    calls.create.mockResolvedValue({})
    const user = userEvent.setup()
    render(<MaintenanceForm open tenantId="org" onOpenChange={vi.fn()} initialIds={new Set(['a'])} />)
    expect(within(screen.getByRole('dialog')).getByLabelText('Only some devices')).toBeChecked()
    expect(await screen.findByRole('checkbox', { name: /router-a/ })).toBeChecked()
    await user.type(screen.getByLabelText('Name'), 'Night')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org', expect.objectContaining({ device_ids: ['a'], suppress_alerts: true })))
  })
})
