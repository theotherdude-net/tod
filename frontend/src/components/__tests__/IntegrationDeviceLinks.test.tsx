import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { Inventory } from '@/components/fleet/IntegrationPreview'
import { UniFiPorts } from '@/components/fleet/UniFiPorts'
import { api } from '@/lib/api'

afterEach(() => vi.restoreAllMocks())

const base = '/api/tenants/org-1/integrations/north'
const device = {
  identity: { source_id: 'ap' },
  name: 'North AP',
  status: 'online',
  address: '192.0.2.8',
  capabilities: ['inventory'],
}

it.each([
  [base, 'router-1', '/tenants/org-1/devices/router-1'],
  [base, 'Pending import', null],
  ['/unassigned', 'router-1', null],
])('links only an assigned tenant and device (%s, %s)', async (url, id, href) => {
  vi.spyOn(api, 'get').mockResolvedValue({
    data: { devices: [device], total: 1, next_offset: null, candidates: {}, linked: { ap: id } },
  })
  render(<Inventory base={url} managed onPorts={vi.fn()} />)
  await screen.findByText('North AP')
  const link = screen.queryByRole('link', { name: 'Open device' })
  if (href) expect(link).toHaveAttribute('href', href)
  else expect(link).toBeNull()
})

it.each([
  ['router-1', '/tenants/org-1/devices/router-1?view=traffic'],
  ['Pending import', null],
])('preserves the traffic tab for a linked device (%s)', async (id, href) => {
  vi.spyOn(api, 'get').mockResolvedValue({
    data: [{ id, source_id: 'ap', name: 'North AP', enabled: true, count: 1 }],
  })
  render(<UniFiPorts base={base} managed finish={vi.fn()} />)
  await screen.findByText(/SNMP configured/)
  const link = screen.queryByRole('link', { name: 'Open traffic graphs' })
  if (href) expect(link).toHaveAttribute('href', href)
  else expect(link).toBeNull()
})
