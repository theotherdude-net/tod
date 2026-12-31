import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { metricsApi } from '@/lib/api'
import { InterfaceGauges } from '@/components/network/InterfaceGauges'

afterEach(() => { vi.restoreAllMocks() })

it.each(['UniFi uplink', 'ether2'])('separates missing %s from a measured zero', async (missing) => {
  vi.spyOn(metricsApi, 'interfaceList').mockResolvedValue(['ether1', missing])
  const point = { interface: 'ether1', avg_rx_bps: 0, avg_tx_bps: null, max_rx_bps: null, max_tx_bps: null }
  vi.spyOn(metricsApi, 'interfaces').mockResolvedValue([
    { ...point, bucket: '2026-01-01T00:02:00Z' },
    { ...point, bucket: '2026-01-01T00:01:00Z', avg_rx_bps: 100 },
  ])
  render(<InterfaceGauges tenantId="tenant" deviceId={missing} active />)
  expect(await screen.findByText(/1 without readings/)).toBeVisible()
  expect(screen.getByText(missing)).not.toBeVisible()
  expect(screen.getByText(/0 bps ↓$/)).toBeVisible()
  expect(screen.queryByText(/Est\./)).toBeNull()
  expect(screen.getByText('TX —')).toBeVisible()
})
