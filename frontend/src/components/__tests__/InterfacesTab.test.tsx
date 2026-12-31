import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { InterfacesTab } from '@/components/monitoring/InterfacesTab'

afterEach(() => vi.restoreAllMocks())

const health = (names: string[]) => ({
  as_of: '2026-01-01T00:00:00Z',
  examined_from: '2025-12-31T23:45:00Z',
  cut: [],
  window_minutes: 15,
  limits: { flapping: 3, errors_rising: 3, speed_drop: 10 },
  unnamed_link_downs: 0,
  items: names.map((interface_) => ({
    interface: interface_, at: '2026-01-01T00:00:00Z', oper_up: true, speed_mbps: 1000, median_speed_mbps: 1000,
    errors: 0, fcs_errors: 0, drops: 0, link_downs: 0, measures: {}, findings: [],
  })),
})
/** A device with no traffic samples and no interface list, with or without link health readings. */
const serve = (names: string[]) =>
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: String(url).endsWith('/link-health') ? health(names) : [],
  }))

it('does not say no interfaces were discovered under a link health table that lists some', async () => {
  serve(['ether1', 'ether2'])
  render(<InterfacesTab tenantId="org" deviceId="d1" />)
  expect(await screen.findByRole('rowheader', { name: 'ether1' })).toBeInTheDocument()
  expect(await screen.findByText('No traffic samples for this device in the selected time range.')).toBeInTheDocument()
  expect(screen.queryByText('No interfaces discovered for this device.')).toBeNull()
})

it('still says no interfaces were discovered when link health has none either', async () => {
  serve([])
  render(<InterfacesTab tenantId="org" deviceId="d1" />)
  expect(await screen.findByText('No interfaces discovered for this device.')).toBeInTheDocument()
})
