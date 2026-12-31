// The incident page and list: the four answers in words, what is not known said so, and actions for operators only.
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { AxiosError } from 'axios'
import { render, screen, within } from '@/test/test-utils'
import { api } from '@/lib/api'
import type { Incident, IncidentDetail } from '@/lib/incidentsApi'
import { IncidentList } from './IncidentList'
import { IncidentPage } from './IncidentPage'

const role = vi.hoisted(() => ({ write: true, root: false }))
const confirm = vi.hoisted(() => vi.fn(async () => true))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'u', tenant_id: 'org' } }),
  canWrite: () => role.write, isOperator: () => role.write, isSuperAdmin: () => role.root,
}))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: confirm }))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: ReactNode }) => <a href="/device">{children}</a> }))
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ to, params, children }: { to: string; params?: Record<string, string>; children: ReactNode }) =>
    <a href={Object.entries(params ?? {}).reduce((path, [k, v]) => path.replace('$' + k, v), to)}>{children}</a>,
}))

const row = (more: Partial<Incident> = {}): Incident => ({
  id: 'i1', state: 'open', title: 'gate went offline, with 6 devices behind it', opened_at: '2026-03-01T10:00:00Z', ended_at: null,
  severity: 'critical', sites: ['Harbor'], devices: 7, alerts: 7, firing: 7, waiting: 7, ...more,
})
const detail = (more: Partial<IncidentDetail> = {}): IncidentDetail => ({
  ...row(), said: [
    { what: 'Stopped responding', devices: 7, hostname: null, alerts: 7, first: '2026-03-01T10:00:00Z', last: '2026-03-01T10:00:14Z' },
    { what: 'Processor load is high', devices: 1, hostname: 'gate', alerts: 3, first: '2026-03-01T10:01:00Z', last: '2026-03-01T10:01:00Z' },
  ],
  members: Array.from({ length: 7 }, (_, n) => ({ id: 'd' + n, hostname: 'unit-' + n, site: 'Harbor', status: n ? 'offline' : 'online', firing: true })),
  changes: [{ at: '2026-03-01T09:58:00Z', at_source: 'received', kind: 'operator_action', device_id: 'd0', hostname: 'gate', title: 'Sam changed the configuration', severity: null, source_ref: 'c' }],
  helped: [{ id: 'h', text: 'Replaced the cable', at: '2026-01-12T10:00:00Z', role: 'operator', hostname: 'gate', same_device: true, incident_id: 'i0' }],
  note_alert: 'a1', fix_alert: null, ...more,
})
let answers: Record<string, unknown>
beforeEach(() => {
  role.write = true
  role.root = false
  confirm.mockClear()
  answers = {
    '/incidents/i1': detail(),
    '/timeline': { entries: [
      { at: '2026-03-01T10:00:00Z', at_source: 'collected', kind: 'alert', device_id: 'd0', hostname: 'gate', title: 'Stopped responding', severity: 'critical', source_ref: 'a1' },
      { at: '2026-03-01T10:00:05Z', at_source: 'received', kind: 'log', device_id: 'd1', hostname: 'ap', title: 'link down', severity: 'warning', source_ref: 'l1' },
    ], truncated: [{ kind: 'log', shown: 200, total: null }], devices: [{ id: 'd0', hostname: 'gate' }], devices_left_out: 0 },
    '/incidents': { items: [row()], more: false },
  }
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const key = Object.keys(answers).find((k) => String(url).endsWith(k))!
    if (answers[key] instanceof Error) throw answers[key]
    return { data: answers[key] }
  })
})
afterEach(() => vi.restoreAllMocks())
const show = () => render(<IncidentPage tenantId="org" incidentId="i1" />)
const answer = async (name: string) => within((await screen.findByRole('heading', { level: 2, name })).parentElement!)

it('answers the four questions, in reading order, then shows the timeline', async () => {
  show()
  expect(await screen.findByRole('heading', { level: 1, name: 'gate went offline, with 6 devices behind it' })).toBeInTheDocument()
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
    'What happened', 'Who is affected', 'What changed', 'What helped before', 'Timeline',
  ])
  const happened = await answer('What happened')
  expect(happened.getByText(/^Stopped responding: 7 devices, from \d\d:00:00 to \d\d:00:14$/)).toBeInTheDocument()
  expect(happened.getByText(/^Processor load is high: gate, 3 times, at \d\d:01:00$/)).toBeInTheDocument()
  const who = await answer('Who is affected')
  expect(who.getByText('7 devices at Harbor')).toBeInTheDocument()
  // Now is said as now: a device that has come back is not called affected still.
  expect(who.getByText('Online now')).toBeInTheDocument()
  expect(who.getAllByRole('listitem')).toHaveLength(6)
  await userEvent.click(who.getByRole('button', { name: 'Show 1 more' }))
  expect(who.getAllByRole('listitem')).toHaveLength(7)
  expect((await answer('What changed')).getByText('Sam changed the configuration')).toBeInTheDocument()
  const helped = await answer('What helped before')
  expect(helped.getByText(/Replaced the cable/)).toBeInTheDocument()
  expect(helped.getByRole('link', { name: 'Open that incident' })).toHaveAttribute('href', '/tenants/org/incidents/i0')
  expect(helped.getByText('A lead, not a cause. Check that this is the same fault first.')).toBeInTheDocument()
  expect(await screen.findByText('Stopped responding')).toBeInTheDocument()
  expect(screen.getByText('Log: the first 200 shown')).toBeInTheDocument()
})

it('says when nothing changed and nothing helped before, in place of an empty box', async () => {
  answers['/incidents/i1'] = detail({ changes: [], helped: [] })
  show()
  expect((await answer('What changed')).getByText(/^No recorded change in the day before/)).toBeInTheDocument()
  expect((await answer('What helped before')).getByText(/^No saved fix for this kind of incident/)).toBeInTheDocument()
})

it('lets an operator acknowledge every alert and close, and says what still fires', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { changed: true, count: 7 } })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Acknowledge 7 alerts' }))
  expect(post).toHaveBeenLastCalledWith('/api/tenants/org/incidents/i1/actions', { action: 'acknowledge' })
  await userEvent.click(screen.getByRole('button', { name: 'Close incident' }))
  expect(confirm).toHaveBeenCalledWith('Close this incident? 7 alerts are still firing and will stay on the Alerts page.', undefined, 'Close incident')
  expect(post).toHaveBeenLastCalledWith('/api/tenants/org/incidents/i1/actions', { action: 'close' })
  confirm.mockResolvedValueOnce(false)
  post.mockClear()
  await userEvent.click(screen.getByRole('button', { name: 'Close incident' }))
  expect(post).not.toHaveBeenCalled()
})

it('offers a viewer no action, and nobody an action that would do nothing', async () => {
  role.write = false
  const { unmount } = show()
  await screen.findByRole('heading', { level: 1 })
  expect(screen.queryByRole('button', { name: /Acknowledge|Close/ })).toBeNull()
  unmount()
  role.write = true
  answers['/incidents/i1'] = detail({ state: 'closed', ended_at: '2026-03-01T10:05:00Z', waiting: 0, firing: 0 })
  show()
  expect(await screen.findByText('Lasted 5 min')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Acknowledge|Close/ })).toBeNull()
})

it('tells a missing incident from one that did not load, and keeps the page when only the timeline fails', async () => {
  answers['/timeline'] = new Error('down')
  const { unmount } = show()
  expect(await screen.findByText(/The timeline did not load|down/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'What happened' })).toBeInTheDocument()
  unmount()
  answers['/incidents/i1'] = new AxiosError('no', undefined, undefined, undefined, { status: 404, data: {} } as never)
  const missing = show()
  expect(await screen.findByText(/^This incident doesn’t exist/)).toBeInTheDocument()
  missing.unmount()
  answers['/incidents/i1'] = new AxiosError('no', undefined, undefined, undefined, { status: 500, data: {} } as never)
  show()
  expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
})

it('lists open incidents first, and past ones when asked', async () => {
  render(<IncidentList />)
  const link = await screen.findByRole('link', { name: /gate went offline/ })
  expect(link).toHaveAttribute('href', '/tenants/org/incidents/i1')
  expect(link).toHaveTextContent('Harbor · 7 alerts')
  answers['/incidents'] = { items: [], more: false }
  await userEvent.click(screen.getByRole('button', { name: 'Past' }))
  expect(await screen.findByText('No past incident yet.')).toBeInTheDocument()
  expect(api.get).toHaveBeenLastCalledWith('/api/tenants/org/incidents', { params: { state: 'past', limit: 50 } })
})

it('never calls a failed read an empty list, and asks a super admin for an organization', async () => {
  answers['/incidents'] = new Error('down')
  const { unmount } = render(<IncidentList />)
  expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
  expect(screen.queryByText(/No open incident/)).toBeNull()
  unmount()
  role.root = true
  render(<IncidentList />)
  expect(screen.getByText('Choose an organization at the top to see its incidents.')).toBeInTheDocument()
})

it('says the same change on several devices once', async () => {
  const change = (n: number, minutes: number, title = 'Upstream device set to core') => ({
    ...detail().changes[0], hostname: 'unit-' + n, title, at: new Date(Date.parse('2026-03-01T09:00:00Z') - minutes * 60000).toISOString(),
  })
  answers['/incidents/i1'] = detail({ changes: [change(1, 0), change(2, 1), change(3, 2), change(3, 40), change(4, 2, 'Something else')] })
  show()
  const changed = await answer('What changed')
  expect(changed.getAllByRole('listitem')).toHaveLength(3)
  expect(changed.getByText(/unit-1 and 2 other devices/)).toBeInTheDocument()
})
