import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { TemplatesPage } from '../templates/TemplatesPage'
import { PushProgressPanel } from '../templates/PushProgressPanel'

const at = vi.hoisted(() => ({ role: 'operator', confirm: vi.fn() }))
const calls = vi.hoisted(() => ({
  list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), recentPushes: vi.fn(), pushStatus: vi.fn(), controlPush: vi.fn(),
}))
vi.mock('@/lib/auth', async () => ({
  ...(await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')),
  useAuth: () => ({ user: { id: 'u', role: at.role, tenant_id: 'org' } }),
}))
vi.mock('@/lib/templatesApi', () => ({ templatesApi: calls }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <span>{children}</span> }))

const refusal = (detail: string, status = 422) => new AxiosError('Request failed with status code ' + status, undefined, undefined, undefined,
  { status, data: { detail } } as AxiosResponse)
const summary = (id: string, name: string, tags: string[]) => ({
  id, name, tags, description: null, variable_count: 1, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
})
const full = { ...summary('a', 'Clock', ['time']), content: '/system ntp client set enabled={{ on }}', variables: [{ name: 'on', type: 'string', default: null, description: null }] }

beforeEach(() => {
  vi.clearAllMocks()
  at.role = 'operator'
  calls.list.mockResolvedValue([summary('a', 'Clock', ['time']), summary('b', 'Filter', ['security'])])
  calls.recentPushes.mockResolvedValue([])
  calls.get.mockResolvedValue(full)
})

describe('Templates', () => {
  it('keeps every tag in reach while one is chosen', async () => {
    const user = userEvent.setup()
    calls.list.mockImplementation(async (_org: string, tag?: string) =>
      [summary('a', 'Clock', ['time']), summary('b', 'Filter', ['security'])].filter(t => !tag || t.tags.includes(tag)))
    render(<TemplatesPage />)
    await user.click(await screen.findByRole('button', { name: 'time' }))
    await waitFor(() => expect(screen.queryByText('Filter')).toBeNull())
    await user.click(screen.getByRole('button', { name: 'security' }))
    expect(await screen.findByText('Filter')).toBeVisible()
    expect(screen.queryByText('Clock')).toBeNull()
  })

  it('lets a viewer read a template and change nothing', async () => {
    at.role = 'viewer'
    const user = userEvent.setup()
    render(<TemplatesPage />)
    await user.click(await screen.findByRole('button', { name: /^Clock/ }))
    expect(await screen.findByLabelText('Commands')).toHaveAttribute('readonly')
    for (const name of [/save/i, /delete/i, /push/i]) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('says why a template did not open', async () => {
    calls.get.mockRejectedValue(refusal('Template a not found', 404))
    const user = userEvent.setup()
    render(<TemplatesPage />)
    await user.click(await screen.findByRole('button', { name: /^Clock/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Template a not found')
  })

  it('lists the values a template uses without being asked, and saves them', async () => {
    const user = userEvent.setup()
    calls.create.mockRejectedValueOnce(refusal('Name is taken', 409)).mockResolvedValue(full)
    render(<TemplatesPage />)
    await user.click(await screen.findByRole('button', { name: 'New template' }))
    await user.type(screen.getByLabelText('Name'), 'Resolver')
    await user.click(screen.getByLabelText('Commands'))
    await user.paste('/ip dns set servers={{ dns }}\n{% for p in ports %}{{ p }}{% endfor %}{% if log %}# {{ note | default("") }}{% endif %} {{ device.hostname }}')
    const values = screen.getByRole('list', { name: 'Values' })
    expect(within(values).getAllByLabelText('Value name').map(i => (i as HTMLInputElement).value)).toEqual(['dns', 'log', 'note'])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Name is taken')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledTimes(2))
    expect(calls.create.mock.lastCall![1].variables.map((v: { name: string }) => v.name)).toEqual(['dns', 'log', 'note'])
  })

  it('asks before throwing away edits, and only then', async () => {
    const user = userEvent.setup()
    render(<TemplatesPage />)
    await user.click(await screen.findByRole('button', { name: /^Clock/ }))
    await user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(at.confirm).not.toHaveBeenCalled()
    await user.click(await screen.findByRole('button', { name: /^Clock/ }))
    await user.type(await screen.findByLabelText('Name'), ' two')
    at.confirm.mockResolvedValue(false)
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(at.confirm).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText('Name')).toHaveValue('Clock two')
  })

  it('waits for an operator to resume a rollout paused by another push', async () => {
    const user = userEvent.setup()
    const reason = 'Another template push is running on this device. Resume after it finishes.'
    const job = { device_id: 'd', hostname: 'edge', status: 'paused', error_message: reason, started_at: null, completed_at: null }
    calls.pushStatus.mockResolvedValue({ rollout_id: 'r', jobs: [job] })
    calls.controlPush.mockImplementationOnce(async () => {
      calls.pushStatus.mockResolvedValue({ rollout_id: 'r', jobs: [{ ...job, status: 'pushing', error_message: null }] })
    })
    render(<PushProgressPanel tenantId="org" rolloutId="r" onClose={vi.fn()} />)
    expect(await screen.findByText(reason)).toBeVisible()
    expect(calls.controlPush).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Resume 1 remaining' }))
    await waitFor(() => expect(screen.queryByText(reason)).not.toBeInTheDocument())
    expect(calls.controlPush).toHaveBeenCalledTimes(1)
    expect(calls.controlPush).toHaveBeenCalledWith('org', 'r', 'resume')
  })

  it('shows the whole reason a push failed on a device', async () => {
    const reason = 'failure: address pool "clients" is in use by the DHCP server on bridge-lan, line 14'
    calls.pushStatus.mockResolvedValue({ rollout_id: 'r', jobs: [
      { device_id: 'd', hostname: 'edge', status: 'failed', error_message: reason, started_at: null, completed_at: null }] })
    render(<PushProgressPanel tenantId="org" rolloutId="r" onClose={vi.fn()} />)
    expect((await screen.findByText(reason)).className).not.toMatch(/truncate/)
  })
})
