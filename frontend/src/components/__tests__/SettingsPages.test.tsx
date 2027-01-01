import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { api } from '@/lib/api'
import { checkWarning } from '@/test/warningDialog'
import { SettingsPage } from '../settings/SettingsPage'
import { ApiKeysPage } from '../settings/ApiKeysPage'
import { CredentialLog } from '../transparency/CredentialLog'

const at = vi.hoisted(() => ({ role: 'super_admin', confirm: vi.fn() }))
vi.mock('@/lib/api', async (original) => {
  const actual = await original<typeof import('@/lib/api')>()
  for (const verb of ['get', 'post', 'put', 'delete'] as const) vi.spyOn(actual.api, verb)
  return actual
})
vi.mock('@/lib/auth', async () => ({
  ...(await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')),
  useAuth: () => ({ user: { id: 'u', email: 'pat@example.net', role: at.role, tenant_id: at.role === 'super_admin' ? null : 'org', auth_version: 1 }, logout: vi.fn() }),
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn(), Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a> }))

const refusal = (detail: string, status = 503) => new AxiosError('Request failed with status code ' + status, undefined, undefined, undefined,
  { status, data: { detail } } as AxiosResponse)
const smtp = { smtp_host: 'mail.example.net', smtp_port: 587, smtp_user: 'tod', smtp_use_tls: false, smtp_from_address: 'tod@example.net', smtp_provider: 'custom', smtp_password_set: true, source: 'database' }
const key = (id: string, more = {}) => ({ id, name: 'Key ' + id, key_prefix: 'tod_' + id, scopes: ['devices:read'], expires_at: null, last_used_at: null, created_at: '2026-01-01T00:00:00Z', revoked_at: null, ...more })
let answers: Record<string, unknown>

beforeEach(() => {
  // Checkboxes inside a form measure themselves.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  at.role = 'super_admin'
  at.confirm.mockReset()
  answers = { '/smtp': smtp, '/api-keys': [key('a')], '/terminal-keys': { keys: [] } }
  for (const verb of ['get', 'post', 'put', 'delete'] as const) vi.mocked(api[verb]).mockReset()
  vi.mocked(api.get).mockImplementation(async (url) => {
    const found = Object.entries(answers).find(([end]) => String(url).endsWith(end))?.[1] ?? []
    if (found instanceof Error) throw found
    return { data: found }
  })
})

describe('Settings', () => {
  it('says in words what this account may do', async () => {
    at.role = 'operator'
    render(<SettingsPage />)
    expect(screen.getByText(/can change devices but not delete them/i)).toBeVisible()
    expect(screen.queryByText('System email')).toBeNull()
  })

  it('announces the warning before deleting an account and requires both fields', async () => {
    at.role = 'operator'
    const user = userEvent.setup()
    render(<SettingsPage />)
    const opener = screen.getByRole('button', { name: 'Delete…' })
    await checkWarning(opener, 'Delete your account?',
      'This can’t be undone. It removes your account, your TOD API keys and your encryption keys. Your entries in the audit log stay, without your name.')
    await user.click(opener)
    const form = within(await screen.findByRole('dialog'))
    const submit = form.getByRole('button', { name: 'Delete my account' })
    expect(submit).toBeDisabled()
    const password = form.getByLabelText('Current password')
    const confirmation = form.getByLabelText('Type DELETE to confirm')
    await user.type(confirmation, 'DELETE')
    expect(submit).toBeDisabled()
    await user.type(password, 'fixture')
    expect(submit).toBeEnabled()
    await user.clear(confirmation)
    expect(submit).toBeDisabled()
    await user.click(form.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(opener).toHaveFocus())
    expect(api.delete).not.toHaveBeenCalled()
  })

  it('does not offer an empty mail form when the setup could not be read', async () => {
    answers['/smtp'] = refusal('Settings are unavailable')
    render(<SettingsPage />)
    expect(await screen.findByText(/Settings are unavailable/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Set up email' })).toBeNull()
  })

  it('saves mail only after the test message went out, and shows the reason when it did not', async () => {
    vi.mocked(api.post).mockResolvedValueOnce({ data: { success: false, message: 'Login refused by mail.example.net' } }).mockResolvedValue({ data: { success: true, message: 'Sent' } })
    vi.mocked(api.put).mockResolvedValue({ data: {} })
    const user = userEvent.setup()
    render(<SettingsPage />)
    expect(
      await screen.findByText('TOD sends mail through mail.example.net as tod@example.net.'),
    ).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Set up email' }))
    const form = within(screen.getByRole('dialog'))
    expect(form.getByLabelText('Server')).toHaveValue('mail.example.net')
    await user.type(form.getByLabelText('Send a test to'), 'pat@example.net')
    await user.click(form.getByRole('button', { name: 'Test and save' }))
    expect(await form.findByRole('alert')).toHaveTextContent('Login refused by mail.example.net')
    expect(api.put).not.toHaveBeenCalled()
    await user.click(form.getByRole('button', { name: 'Test and save' }))
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/settings/smtp', expect.objectContaining({ smtp_host: 'mail.example.net', smtp_password: undefined })))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

describe('TOD API keys', () => {
  it('tells a failed read from having no keys', async () => {
    answers['/api-keys'] = refusal('Keys are unavailable')
    render(<ApiKeysPage tenantId="org" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Keys are unavailable')
    expect(screen.queryByText(/no TOD API keys/i)).toBeNull()
  })

  it('keeps a new key on screen until the person says they have it', async () => {
    vi.mocked(api.post).mockResolvedValue({ data: { ...key('n'), key: 'tod_secret_example' } })
    const user = userEvent.setup()
    render(<ApiKeysPage tenantId="org" />)
    await user.click(screen.getByRole('button', { name: 'Create TOD API key' }))
    await user.type(screen.getByLabelText('Key name'), 'Script')
    await user.click(screen.getByLabelText('Devices: Read'))
    await user.click(screen.getByRole('button', { name: 'Create Key' }))
    expect(await screen.findByText('tod_secret_example')).toBeVisible()
    await user.keyboard('{Escape}')
    await user.click(document.querySelector('[data-state=open]')!)
    expect(screen.getByText('tod_secret_example')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'I have saved it' }))
    expect(screen.queryByText('tod_secret_example')).toBeNull()
  })

  it('says why a key was not revoked', async () => {
    at.confirm.mockResolvedValue(true)
    vi.mocked(api.delete).mockRejectedValue(refusal('API key not found or already revoked.', 404))
    render(<ApiKeysPage tenantId="org" />)
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke Key a' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already revoked')
  })
})

it('shows the daily totals of credential use only when there are some', async () => {
  const stats = { total_events: 10, earlier_events: 8, events_last_24h: 1, unique_devices: 1, justification_breakdown: {}, action_breakdown: {} }
  Object.assign(answers, {
    '/stats': stats,
    '/transparency-logs': { items: [], total: 0 },
    '/days': { items: [{ day: '2026-01-05', device_id: 'd', device_name: 'tower', action: 'decrypt_credentials', justification: 'poller_poll', uses: 104 }], total: 1 },
  })
  const view = render(<CredentialLog tenantId="org" />)
  await userEvent.click(await screen.findByRole('button', { name: 'Older than 90 days' }))
  expect((await screen.findByText('tower')).closest('li')).toHaveTextContent('104 times')
  view.unmount()
  answers['/stats'] = { ...stats, earlier_events: 0 }
  render(<CredentialLog tenantId="org" />)
  await screen.findByText(/10 times/)
  expect(screen.queryByRole('button', { name: 'Older than 90 days' })).toBeNull()
})
