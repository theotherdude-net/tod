import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { SiteAlerts } from '../sites/SiteAlerts'

const at = vi.hoisted(() => ({ writes: true }))
const calls = vi.hoisted(() => ({ rules: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), events: vi.fn(), resolve: vi.fn() }))
vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  alertRulesApi: { list: calls.rules, create: calls.create, update: calls.update, delete: calls.remove },
  alertEventsApi: { list: calls.events, resolve: calls.resolve },
}))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), canWrite: () => at.writes }))

const rule = { id: 'r', name: 'Half down', rule_type: 'device_offline_percent', threshold_value: 50, threshold_unit: '%', description: null, enabled: true, sector_id: null }
const event = { id: 'e', severity: 'critical', message: '3 of 4 devices offline', state: 'active', triggered_at: new Date().toISOString(), resolved_at: null, resolved_by: null }

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  at.writes = true
  calls.rules.mockResolvedValue({ items: [rule], total: 1 })
  calls.events.mockResolvedValue({ items: [event, { ...event, id: 'f', message: 'Older', state: 'resolved', resolved_at: event.triggered_at, resolved_by: 'some-raw-id' }], total: 2 })
})

it('tells a failed read from having none', async () => {
  calls.rules.mockRejectedValue(new Error('Rules are unavailable'))
  calls.events.mockRejectedValue(new Error('Events are unavailable'))
  render(<SiteAlerts tenantId="org" siteId="s" />)
  expect(await screen.findByText(/Rules are unavailable/)).toBeVisible()
  expect(await screen.findByText(/Events are unavailable/)).toBeVisible()
  expect(screen.queryByText(/^No /)).toBeNull()
})

it('reads a rule as a sentence and changes it with the reason in view', async () => {
  calls.update.mockRejectedValueOnce(new Error('Threshold is out of range')).mockResolvedValue({})
  const user = userEvent.setup()
  render(<SiteAlerts tenantId="org" siteId="s" />)
  expect(await screen.findByText('More than 50% of devices offline')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Edit Half down' }))
  const form = within(screen.getByRole('dialog'))
  await user.click(form.getByRole('button', { name: 'Save' }))
  expect(await form.findByRole('alert')).toHaveTextContent('out of range')
  await user.click(form.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('says when an alert waits for a second check, and that site alerts notify no one', async () => {
  calls.events.mockResolvedValue({ items: [{ ...event, consecutive_hits: 1 }, { ...event, id: 'g', message: 'Held', consecutive_hits: 2 }], total: 2 })
  render(<SiteAlerts tenantId="org" siteId="s" />)
  expect((await screen.findByText('3 of 4 devices offline')).closest('li')).toHaveTextContent('Seen once')
  expect(screen.getByText('Held').closest('li')).not.toHaveTextContent('Seen once')
  expect(screen.getByText(/not sent to channels/)).toBeVisible()
})

it('shows a viewer the alerts without actions, and never a raw id', async () => {
  at.writes = false
  render(<SiteAlerts tenantId="org" siteId="s" />)
  expect(await screen.findByText('3 of 4 devices offline')).toBeVisible()
  await screen.findByText('Half down')
  expect(screen.queryByRole('button', { name: /Resolve|Edit|Delete|New/ })).toBeNull()
  expect(document.body).not.toHaveTextContent('some-raw-id')
})
