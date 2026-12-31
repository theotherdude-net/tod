import { expect, it } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { RouterSetupHelp } from '@/components/fleet/RouterSetupHelp'
import { routerCommands } from '@/lib/routerSetup'

it('builds the commands for one address and nothing else', () => {
  expect(routerCommands('192.0.2.10', 514)).toEqual([
    '/system logging action add name=tod target=remote remote=192.0.2.10 remote-port=514 remote-protocol=udp remote-log-format=syslog syslog-time-format=iso8601',
    '/system logging add action=tod topics=info',
    '/system logging add action=tod topics=warning',
    '/system logging add action=tod topics=error',
    '/system logging add action=tod topics=critical',
    '/snmp set enabled=yes trap-target=192.0.2.10 trap-version=2 trap-generators=interfaces,start-trap',
  ])
  expect(routerCommands('2001:db8::10', 5514)?.[0]).toContain('remote=2001:db8::10 remote-port=5514')
  for (const bad of ['', 'router.example', '192.0.2.10; /system reset', '192.0.2.300', '0.0.0.0', '::', '192.0.2.10 x'])
    expect(routerCommands(bad, 514)).toBeNull()
  for (const port of [0, 65536, 1.5, NaN]) expect(routerCommands('192.0.2.10', port)).toBeNull()
})

it('shows commands only after a valid address and says TOD does not apply them', async () => {
  render(<RouterSetupHelp />)
  await userEvent.click(screen.getByText('RouterOS setup commands'))
  expect(screen.getByText(/TOD does not change the router/)).toBeInTheDocument()
  expect(screen.getByText(/central collector/)).toBeInTheDocument()
  expect(screen.queryByText(/remote poller listener/i)).not.toBeInTheDocument()
  expect(screen.getByText(/existing trap targets/)).toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: 'Commands' })).not.toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Address the router sends to'), '192.0.2.300')
  expect(screen.getByText('Enter one IPv4 or IPv6 address.')).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Address the router sends to'))
  await userEvent.type(screen.getByLabelText('Address the router sends to'), '192.0.2.10')
  const out = screen.getByRole('textbox', { name: 'Commands' }) as HTMLTextAreaElement
  expect(out.readOnly).toBe(true)
  expect(out.value).toContain('remote=192.0.2.10 remote-port=514')
  expect(out.value).toContain('trap-target=192.0.2.10')
  const flows = screen.getByRole('textbox', { name: 'Flow export commands' }) as HTMLTextAreaElement
  expect(flows.readOnly).toBe(true)
  expect(screen.getByText(/FastTrack.*Traffic Flow/i)).toBeInTheDocument()
  expect(screen.getByText(/RouterOS.*NetFlow v5/)).toBeInTheDocument()
  expect(flows.value).toContain('active-flow-timeout=1m')
  expect(flows.value).toContain('dst-address=192.0.2.10 port=2055 version=ipfix')
  expect(screen.getByText(/MikroTik documents that traffic forwarded in hardware is not exported\./)).toBeInTheDocument()
})
