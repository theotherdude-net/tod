import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { UniFiInterfaces } from '@/components/monitoring/UniFiInterfaces'
import { metricsApi } from '@/lib/api'

afterEach(() => vi.restoreAllMocks())

it('keeps link capacity distinct from speed and preserves zero retries', async () => {
  vi.spyOn(metricsApi, 'unifiInterfaces').mockResolvedValue({
    observed_at: new Date().toISOString(),
    ports: [
      {
        idx: 5,
        snmp_name: 'eth4',
        connector: 'SFPPLUS',
        state: 'DOWN',
        speedMbps: 10,
        maxSpeedMbps: 10000,
        poe: null,
      },
    ],
    radios: [
      {
        frequencyGHz: 5,
        channel: 149,
        channelWidthMHz: 80,
        wlanStandard: '802.11be',
      },
    ],
    retries: [{ frequencyGHz: 5, txRetriesPct: 0 }],
  })
  const select = vi.fn()
  render(<UniFiInterfaces onSelectInterface={select} tenantId="lab" deviceId="router" expanded />)
  expect(await screen.findByText('5 · SFP+')).toBeInTheDocument()
  screen.getByRole('button', { name: 'Graph eth4' }).click()
  expect(select).toHaveBeenCalledWith('eth4')
  expect(screen.getByText('10 Gbps')).toBeInTheDocument()
  expect(screen.queryByText('10 Mbps')).toBeNull()
  expect(screen.getByText('TX retries 0.0%')).toBeInTheDocument()
})
