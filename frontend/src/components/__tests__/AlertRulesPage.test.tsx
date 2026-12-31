import { beforeEach, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { AlertRulesPage } from '../alerts/AlertRulesPage'

const at = vi.hoisted(() => ({ writes: true, confirm: vi.fn() }))
const calls = vi.hoisted(() => ({
  getAlertRules: vi.fn(), getNotificationChannels: vi.fn(), updateAlertRule: vi.fn(), createAlertRule: vi.fn(), toggleAlertRule: vi.fn(),
  deleteAlertRule: vi.fn(), createChannel: vi.fn(), updateChannel: vi.fn(), deleteChannel: vi.fn(), testChannel: vi.fn(), testSmtp: vi.fn(), previewRule: vi.fn(),
}))
vi.mock('@/lib/alertsApi', () => ({ alertsApi: calls }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: { role: 'operator', tenant_id: 'org' } }), isSuperAdmin: () => false, canWrite: () => at.writes }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  sitesApi: { list: async () => ({ sites: [{ id: 's', name: 'North Ridge' }] }) }, deviceTagsApi: { list: async () => [] }, deviceGroupsApi: { list: async () => [] },
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))

const refusal = (detail: string, status = 422) => new AxiosError('Request failed with status code ' + status, undefined, undefined, undefined,
  { status, data: { detail } } as AxiosResponse)
const rule = (id: string, name: string, more = {}) => ({
  id, tenant_id: 'org', device_id: null, group_id: null, site_id: null, tag_id: null, name, metric: 'cpu_load', operator: 'gt', threshold: 90,
  duration_polls: 3, severity: 'warning', enabled: true, is_default: false, channel_ids: [], created_at: '', ...more,
})
const offline = rule('off', 'Device Offline', { metric: 'device_offline', operator: 'eq', threshold: 1, duration_polls: 1, severity: 'critical', is_default: true })
const mail = { id: 'm', tenant_id: 'org', name: 'Ops mail', channel_type: 'email', smtp_host: 'mail.example.net', smtp_port: 587, smtp_user: 'tod', smtp_use_tls: false, from_address: 'tod@example.net', to_address: 'ops@example.net', created_at: '' }
const hook = { id: 'h', tenant_id: 'org', name: 'Pager', channel_type: 'webhook', webhook_url: 'https://example.com/hook/secret', created_at: '' }
const row = async (name: string) => (await screen.findByText(name)).closest('li')!

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  at.writes = true
  calls.getAlertRules.mockResolvedValue([offline, rule('c', 'Busy CPU'), rule('d', 'Hot', { metric: 'temperature', site_id: 's', channel_ids: ['m'] })])
  calls.getNotificationChannels.mockResolvedValue([mail, hook])
})

it('says who each rule tells, and that some tell no one', async () => {
  render(<AlertRulesPage />)
  // With no channel of its own, only the offline rule reaches them all.
  expect(await row('Device Offline')).toHaveTextContent('Tells every channel')
  expect(await row('Busy CPU')).toHaveTextContent('Shown in TOD only')
  expect(await row('Hot')).toHaveTextContent('Tells Ops mail')
  expect(await row('Hot')).toHaveTextContent('North Ridge')
})

it('lets the offline rule choose channels without changing what it watches', async () => {
  calls.updateAlertRule.mockResolvedValue({})
  const user = userEvent.setup()
  render(<AlertRulesPage />)
  await user.click(await screen.findByRole('button', { name: 'Edit Device Offline' }))
  const form = within(screen.getByRole('dialog'))
  expect(form.queryByLabelText('Threshold')).toBeNull()
  expect(form.queryByText('Metric')).toBeNull()
  await user.click(await form.findByRole('checkbox', { name: /Pager/ }))
  await user.click(form.getByRole('button', { name: 'Update' }))
  await waitFor(() => expect(calls.updateAlertRule).toHaveBeenCalledWith('org', 'off', expect.objectContaining({
    metric: 'device_offline', operator: 'eq', threshold: 1, severity: 'critical', channel_ids: ['h'],
  })))
})

it('gives the reason a test message failed, beside its channel', async () => {
  calls.testChannel.mockRejectedValue(refusal('Test notification failed. Verify the receiver and tenant allowlist.'))
  render(<AlertRulesPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Test Pager' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Verify the receiver')
})

it('sends a test after an email channel is changed only with the fields shown, and keeps the form on refusal', async () => {
  calls.updateChannel.mockRejectedValue(refusal('Invalid email address'))
  const user = userEvent.setup()
  render(<AlertRulesPage />)
  await user.click(await screen.findByRole('button', { name: 'Edit Ops mail' }))
  const form = within(screen.getByRole('dialog'))
  expect(form.getByLabelText('Send alerts to')).toHaveValue('ops@example.net')
  expect(form.getByLabelText('Password')).toHaveValue('')
  await user.click(form.getByRole('button', { name: 'Save' }))
  expect(await form.findByRole('alert')).toHaveTextContent('Invalid email address')
  expect(calls.updateChannel).toHaveBeenCalledWith('org', 'm', expect.not.objectContaining({ smtp_password: expect.anything() }))
})

it('warns which rules lose a channel before it is deleted', async () => {
  at.confirm.mockResolvedValue(false)
  render(<AlertRulesPage />)
  await screen.findByText('Hot')
  await userEvent.click(await screen.findByRole('button', { name: 'Delete Ops mail' }))
  expect(at.confirm).toHaveBeenCalledWith(expect.stringContaining('Hot'), 'Ops mail')
  expect(calls.deleteChannel).not.toHaveBeenCalled()
})

it('offers a viewer nothing to change', async () => {
  at.writes = false
  render(<AlertRulesPage />)
  await screen.findByText('Busy CPU')
  expect(screen.queryByRole('button', { name: /Edit|Delete|Test|Add/ })).toBeNull()
  expect(screen.getByRole('switch', { name: 'Enable Busy CPU' })).toBeDisabled()
})
