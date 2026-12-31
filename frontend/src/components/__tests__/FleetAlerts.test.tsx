import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { alertsApi, type AlertEvent } from '@/lib/alertsApi'
import { AlertsPage } from '../alerts/AlertsPage'

const toast = vi.hoisted(() => vi.fn())
vi.mock('@/components/ui/toast', () => ({ toast }))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: 'super_admin' } }), isSuperAdmin: () => true, canWrite: () => true, isOperator: () => true,
}))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to, params }: { children: ReactNode; to: string; params?: object }) => <a href={to} data-params={JSON.stringify(params)}>{children}</a>,
}))

const alert = (id: string, organization: string, more: Partial<AlertEvent> = {}) => ({
  id, tenant_id: 't-' + organization, tenant_name: organization, device_id: 'd-' + id, device_hostname: 'router-' + id,
  rule_id: null, status: 'firing', severity: 'critical', metric: 'offline', value: null, threshold: null,
  message: `router-${id} is offline`, is_flapping: false, acknowledged_at: null, silenced_until: null,
  fired_at: '2026-12-26T12:00:00Z', resolved_at: null, incident_id: 'i-' + id, ...more,
}) as AlertEvent
const rows = [alert('a', 'Harbor Fiber'), alert('b', 'Ridgeline'), alert('c', 'Ridgeline')]
let acknowledge: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  vi.spyOn(alertsApi, 'getFleetAlerts').mockResolvedValue({ items: rows, total: 3, page: 1, per_page: 50 })
  vi.spyOn(alertsApi, 'getAlerts').mockRejectedValue(new Error('no organization is chosen'))
  acknowledge = vi.spyOn(alertsApi, 'acknowledgeAlert').mockResolvedValue({ status: 'ok', message: '' })
  vi.spyOn(alertsApi, 'silenceAlert').mockResolvedValue({ status: 'ok', message: '' })
})
afterEach(() => { vi.restoreAllMocks(); toast.mockClear() })

it('shows the alerts of every organization and says whose each one is', async () => {
  render(<AlertsPage filters={{ severity: 'critical', q: 'router' }} />)
  expect(await screen.findByText('router-a is offline')).toBeVisible()
  expect(screen.getByText('Harbor Fiber')).toBeVisible()
  expect(screen.getAllByText('Ridgeline')).toHaveLength(2)
  expect(alertsApi.getFleetAlerts).toHaveBeenCalledWith({ page: 1, per_page: 50, severity: 'critical', q: 'router', status: 'firing' })
  expect(alertsApi.getAlerts).not.toHaveBeenCalled()
  // A link goes to the organization of its row.
  expect(screen.getByRole('link', { name: 'router-b' })).toHaveAttribute('data-params', expect.stringContaining('t-Ridgeline'))
})

it('names the organization in the history too', async () => {
  vi.mocked(alertsApi.getFleetAlerts).mockResolvedValue({ items: [alert('z', 'Harbor Fiber', { status: 'resolved' })], total: 1, page: 1, per_page: 50 })
  render(<AlertsPage filters={{ history: true }} />)
  expect(await screen.findByText('Harbor Fiber')).toBeVisible()
})

it('sends every action to the organization of the alert', async () => {
  render(<AlertsPage />)
  await screen.findByText('router-b is offline')
  await userEvent.click(screen.getAllByRole('button', { name: 'Acknowledge' })[1])
  await waitFor(() => expect(acknowledge).toHaveBeenCalledWith('t-Ridgeline', 'b'))
  await userEvent.click(screen.getAllByRole('button', { name: 'Silence' })[0])
  await userEvent.click(await screen.findByRole('menuitem', { name: '1 hour' }))
  await waitFor(() => expect(alertsApi.silenceAlert).toHaveBeenCalledWith('t-Harbor Fiber', 'a', 60))
})

it('goes on after one refusal, keeps that alert selected and names it', async () => {
  acknowledge.mockImplementation(async (tenant: string) => {
    if (tenant === 't-Harbor Fiber') throw new Error('refused')
    return { status: 'ok', message: '' }
  })
  render(<AlertsPage />)
  await screen.findByText('router-a is offline')
  for (const box of screen.getAllByRole('checkbox')) await userEvent.click(box)
  await userEvent.click(screen.getByRole('button', { name: 'Acknowledge 3 selected' }))
  await waitFor(() => expect(toast).toHaveBeenCalledWith({
    title: '2 acknowledged. Not acknowledged: router-a (Harbor Fiber).', variant: 'destructive',
  }))
  expect(acknowledge).toHaveBeenCalledTimes(3)
  expect(screen.getByRole('checkbox', { name: /router-a/ })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: /router-b/ })).not.toBeChecked()
})

it('stops where the server stops, and says so', async () => {
  vi.mocked(alertsApi.getFleetAlerts).mockResolvedValue({ items: rows, total: 4200, page: 1, per_page: 50 })
  render(<AlertsPage />)
  await screen.findByText('router-a is offline')
  expect(screen.getByText('4200 alerts total. The first 1,000 can be paged. Filter or choose an organization to see the rest.')).toBeVisible()
  expect(within(screen.getByText('1 / 20').parentElement!).getAllByRole('button')).toHaveLength(2)
})
