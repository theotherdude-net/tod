import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { api } from '@/lib/api'
import { ReportsPage } from '../reports/ReportsPage'
import { AuditLog } from '../audit/AuditLog'
import { CredentialLog } from '../transparency/CredentialLog'

vi.mock('@/lib/api', async (original) => {
  const actual = await original<typeof import('@/lib/api')>()
  vi.spyOn(actual.api, 'get')
  vi.spyOn(actual.api, 'post')
  return actual
})
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <a>{children}</a> }))

const blobRefusal = (detail: string, status = 503) => new AxiosError('Request failed with status code ' + status, undefined, undefined, undefined,
  { status, data: new Blob([JSON.stringify({ detail })], { type: 'application/json' }) } as AxiosResponse)
const entry = (id: string, more = {}) => ({
  id, user_email: 'pat@example.net', action: 'login_srp', resource_type: null, resource_id: null, device_id: null, device_name: null,
  details: {}, ip_address: '192.0.2.8', created_at: '2026-01-05T12:00:00Z', ...more,
})
let items: ReturnType<typeof entry>[]
const asked = (path: string) => vi.mocked(api.get).mock.calls.filter(([url]) => String(url).endsWith(path)).map(([, c]) => c?.params as Record<string, unknown>)

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  vi.mocked(api.post).mockReset()
  items = [entry('1'), entry('2', { action: 'cert_deploy', device_id: 'd', device_name: 'edge-1', details: { cert_name_on_device: 'portal' } })]
  vi.mocked(api.get).mockImplementation(async (url, config) => {
    const path = String(url)
    if (path.endsWith('/actions')) return { data: ['cert_deploy', 'login_srp', 'zz_new_thing'] }
    if (path.endsWith('/stats')) return { data: { total_events: 1234, events_last_24h: 5, unique_devices: 2, justification_breakdown: { poller_poll: 1230, system: 4 }, action_breakdown: { decrypt_credentials: 1230, create_key_set: 4 } } }
    if (path.endsWith('/transparency-logs')) return { data: { items: [{ ...entry('9'), action: 'decrypt_credentials', justification: 'poller_poll', operator_email: null, correlation_id: 'abc', device_id: 'd', device_name: 'edge-1', resource_type: 'device_credentials' }], total: 1230, page: 1, per_page: 50 } }
    return { data: { items, total: 120, page: (config?.params as { page?: number })?.page, per_page: 50 } }
  })
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }))
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

describe('Reports', () => {
  it('asks for whole days in UTC, as the page and the report say', async () => {
    vi.mocked(api.post).mockResolvedValue({ data: new Blob(['x']), headers: {} })
    const user = userEvent.setup()
    render(<ReportsPage tenantId="org" />)
    expect(screen.queryByLabelText('From')).toBeNull()
    await user.click(screen.getByLabelText(/Alert history/))
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-01-05' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-01-06' } })
    await user.click(screen.getByLabelText('CSV, for a spreadsheet'))
    await user.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/tenants/org/reports/generate', {
      type: 'alert_history', format: 'csv', date_from: '2026-01-05T00:00:00.000Z', date_to: '2026-01-06T23:59:59.999Z',
    }, expect.anything()))
  })

  it('gives the reason inside a refused download', async () => {
    vi.mocked(api.post).mockRejectedValue(blobRefusal('A report is already being generated. Try again shortly.'))
    render(<ReportsPage tenantId="org" />)
    await userEvent.click(screen.getByRole('button', { name: 'Download' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('A report is already being generated')
  })
})

describe('Audit log', () => {
  it('offers the actions it holds in words, and asks for them by their own name', async () => {
    const user = userEvent.setup()
    render(<AuditLog tenantId="org" />)
    expect(await screen.findByRole('button', { name: /Signed in/ })).toBeVisible()
    const kinds = screen.getByLabelText('Action') as HTMLSelectElement
    await waitFor(() => expect([...kinds.options].map(o => o.textContent)).toEqual(['Every action', 'Installed a certificate', 'Signed in', 'Zz new thing']))
    await user.selectOptions(kinds, 'login_srp')
    await waitFor(() => expect(asked('/audit-logs').at(-1)).toMatchObject({ action: 'login_srp', page: 1 }))
  })

  it('has the server search for a person, on every page', async () => {
    render(<AuditLog tenantId="org" />)
    await screen.findByRole('button', { name: /Signed in/ })
    await userEvent.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(asked('/audit-logs').at(-1)).toMatchObject({ page: 2 }))
    await userEvent.type(screen.getByLabelText('Person'), 'pat')
    await waitFor(() => expect(asked('/audit-logs').at(-1)).toMatchObject({ user: 'pat', page: 1 }))
    // Typing is one search, not one for each letter.
    expect(asked('/audit-logs').filter(p => p.user && p.user !== 'pat')).toEqual([])
  })

  it('covers the whole of both days in the browser’s zone', async () => {
    render(<AuditLog tenantId="org" />)
    fireEvent.change(await screen.findByLabelText('From'), { target: { value: '2026-01-05' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-01-05' } })
    await waitFor(() => expect(asked('/audit-logs').at(-1)).toMatchObject({
      date_from: new Date('2026-01-05T00:00:00').toISOString(), date_to: new Date('2026-01-05T23:59:59.999').toISOString(),
    }))
  })

  it('opens an entry from the keyboard and lists its details', async () => {
    render(<AuditLog tenantId="org" />)
    const row = await screen.findByRole('button', { name: /Installed a certificate/ })
    row.focus()
    await userEvent.keyboard('{Enter}')
    expect(row).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('portal')).toBeVisible()
  })

  it('exports what is shown, and says when it could not', async () => {
    render(<AuditLog tenantId="org" />)
    await screen.findByRole('button', { name: /Signed in/ })
    vi.mocked(api.get).mockRejectedValue(blobRefusal('Too busy to export'))
    await userEvent.click(screen.getByRole('button', { name: 'Export' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Too busy to export')
  })
})

describe('Transparency', () => {
  it('offers the reasons and actions the record really holds', async () => {
    const user = userEvent.setup()
    render(<CredentialLog tenantId="org" />)
    expect(await screen.findByText(/1,234 times/)).toHaveTextContent(/5 in the last 24 hours/)
    const reasons = screen.getByLabelText('Reason') as HTMLSelectElement
    expect([...reasons.options].map(o => o.value)).toEqual(['', 'poller_poll', 'system'])
    await user.selectOptions(reasons, 'poller_poll')
    await waitFor(() => expect(asked('/transparency-logs').at(-1)).toMatchObject({ justification: 'poller_poll' }))
  })
})
