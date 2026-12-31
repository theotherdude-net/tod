import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, within } from '@/test/test-utils'
import { LinkHealth } from '@/components/monitoring/LinkHealth'
import { api } from '@/lib/api'

afterEach(() => vi.restoreAllMocks())

const at = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString()
const line = (name: string, more: object = {}) => ({
  interface: name, at: at(1), oper_up: true, speed_mbps: 1000, median_speed_mbps: 1000,
  errors: 0, fcs_errors: 0, drops: 0, link_downs: 0,
  measures: { flapping: 0, errors_rising: 0, speed_drop: 0 }, findings: [],
  ...more,
})
const health = (items: unknown[], more: object = {}) => ({
  as_of: at(0), examined_from: at(15), cut: [], window_minutes: 15,
  limits: { flapping: 3, errors_rising: 3, speed_drop: 10 }, items, unnamed_link_downs: 0, ...more,
})
const row = (name: string) => screen.getByRole('rowheader', { name }).closest('tr') as HTMLElement
const cells = (name: string) => within(row(name)).getAllByRole('cell').map((c) => c.textContent)

it('shows each interface with what is known, what is not, and the server\'s findings in words', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({
    data: health(
      [
        line('ether1'),
        line('ether3', { link_downs: 4, measures: { flapping: 4, errors_rising: 0, speed_drop: 0 }, findings: ['flapping'] }),
        line('sfp1', {
          speed_mbps: 100, errors: 1250, fcs_errors: 40, drops: null,
          measures: { flapping: 0, errors_rising: 3, speed_drop: 90 }, findings: ['errors_rising', 'speed_drop'],
        }),
        // RouterOS does not state a speed: nothing is known about a drop, which is not "no drop".
        line('ether5', { oper_up: false, speed_mbps: null, median_speed_mbps: null, errors: null, fcs_errors: null, link_downs: null, measures: {} }),
        line('bridge', { oper_up: null, speed_mbps: null, median_speed_mbps: null, measures: { flapping: 0, errors_rising: 0 } }),
      ],
      { unnamed_link_downs: 2 },
    ),
  })
  render(<LinkHealth tenantId="org" deviceId="d1" names={['ether1', 'ether3', 'sfp1', 'ether5', 'bridge', 'wlan1', 'UniFi uplink']} />)
  const table = await screen.findByRole('table', { name: 'Link health, last 15 minutes' })
  expect(get).toHaveBeenCalledWith('/api/tenants/org/devices/d1/link-health')
  expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
    'Interface', 'Link', 'Speed', 'Errors', 'FCS errors', 'Drops', 'Link-downs', 'Findings',
  ])
  expect(cells('ether1')).toEqual(['Up', '1,000 Mb/s', '0', '0', '0', '0', 'None'])
  expect(cells('ether3')).toEqual(['Up', '1,000 Mb/s', '0', '0', '0', '4', 'Flapping: 4 link-downs'])
  expect(cells('sfp1')).toEqual([
    'Up', '100 Mb/s · median 1,000 Mb/s', '1,250', '40', 'not known', '0',
    'Errors rising: 3 intervals in a row · Speed drop: 90% below the 24-hour median',
  ])
  expect(cells('ether5')).toEqual([
    'Down', 'not known', 'not known', 'not known', '0', 'not known',
    'Flapping not known · Errors rising not known · Speed drop not known',
  ])
  expect(cells('bridge')).toEqual(['Unknown', 'not known', '0', '0', '0', '0', 'None · Speed drop not known'])
  // Known to the device, absent from the answer: no readings, never healthy. The UniFi pseudo-interface is not one.
  expect(cells('wlan1')).toEqual(['No link readings in the last 15 minutes'])
  expect(screen.queryByRole('rowheader', { name: 'UniFi uplink' })).toBeNull()
  // The text summary comes first and names what has findings.
  expect(screen.getByText('2 of 5 interfaces have findings: ether3 flapping; sfp1 errors rising, speed drop. Nothing is known for 1 other. 1 interface had no readings.')).toBeInTheDocument()
  expect(screen.getByText('2 link-downs could not be tied to an interface.')).toBeInTheDocument()
  expect(
    screen.getByText('A finding is 3 or more link-downs, errors rising in 3 or more intervals in a row, or a speed 10% or more below the median of the previous 24 hours.'),
  ).toBeInTheDocument()
  expect(screen.getByText(/^As of /)).toBeInTheDocument()
  expect(screen.getByText('Link health is kept for 14 days.')).toBeInTheDocument()
})

it('says when there are no findings, when nothing was reported, and never asks while hidden', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: health([line('ether1'), line('ether2')]) })
  const fine = render(<LinkHealth tenantId="org" deviceId="d1" names={['ether1', 'ether2']} />)
  expect(await screen.findByText('No findings on 2 interfaces.')).toBeInTheDocument()
  expect(screen.queryByText(/could not be tied/)).toBeNull()
  fine.unmount()

  get.mockResolvedValue({ data: health([]) })
  const silent = render(<LinkHealth tenantId="org" deviceId="d1" names={['ether1']} />)
  expect(await screen.findByText('No link health readings from this device in the last 15 minutes.')).toBeInTheDocument()
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByText(/No findings/)).toBeNull()
  silent.unmount()

  get.mockClear()
  render(<LinkHealth tenantId="org" deviceId="d1" active={false} />)
  await new Promise((done) => setTimeout(done, 20))
  expect(get).not.toHaveBeenCalled()
})

it('never reports calm for an interface where nothing could be worked out', async () => {
  // No measure at all: the server could not work out flapping, errors or speed for it.
  const blank = (name: string) => line(name, { oper_up: null, speed_mbps: null, median_speed_mbps: null, errors: null, fcs_errors: null, link_downs: null, measures: {} })
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: health([blank('ether1'), blank('ether2')]) })
  const none = render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByText('Nothing is known for 2 interfaces.')).toBeInTheDocument()
  expect(screen.queryByText(/No findings/)).toBeNull()
  none.unmount()

  get.mockResolvedValue({ data: health([blank('ether1')]) })
  const one = render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByText('Nothing is known for 1 interface.')).toBeInTheDocument()
  one.unmount()

  // One measure is enough to say something about an interface.
  get.mockResolvedValue({ data: health([line('ether1'), line('bridge', { measures: { flapping: 0 } }), blank('ether2'), blank('ether3')]) })
  render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByText('No findings on 2 interfaces. Nothing is known for 2 others.')).toBeInTheDocument()
})

it('says so when the server examined less than the window, and stops speaking of 15 minutes', async () => {
  const now = Date.now()
  const cut = (minutes: number, items: unknown[]) =>
    health(items, { as_of: new Date(now).toISOString(), examined_from: new Date(now - minutes * 60000).toISOString(), cut: ['samples'] })
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: cut(7, [line('ether1')]) })
  const some = render(<LinkHealth tenantId="org" deviceId="d1" names={['ether1', 'wlan1']} />)
  // "Loading" is a status too, so the sentence is found by its words and then checked for its role.
  expect(await screen.findByText(
    'This device has more readings than TOD examines at once. What is shown covers the last 7 minutes, not 15, and some interfaces may be missing.',
  )).toHaveAttribute('role', 'status')
  expect(screen.getByRole('table', { name: 'Link health, last 7 minutes' })).toBeInTheDocument()
  expect(cells('wlan1')).toEqual(['No link readings in the last 7 minutes'])
  expect(screen.queryByText(/15 minutes/)).toBeNull()
  some.unmount()

  get.mockResolvedValue({ data: cut(1, []) })
  const none = render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByText(/What is shown covers the last minute, not 15,/)).toBeInTheDocument()
  expect(screen.getByText('No link health readings from this device in the last minute.')).toBeInTheDocument()
  none.unmount()

  // Nothing was cut: the window is the whole 15 minutes and nothing is said.
  get.mockResolvedValue({ data: health([line('ether1')]) })
  render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByRole('table', { name: 'Link health, last 15 minutes' })).toBeInTheDocument()
  expect(screen.queryByText(/more readings than TOD examines/)).toBeNull()
})

it('tells a failed read from no findings, offers a retry, and marks an old answer', async () => {
  const get = vi.spyOn(api, 'get').mockRejectedValue(new Error('down'))
  const { queryClient } = render(<LinkHealth tenantId="org" deviceId="d1" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Link health could not be read.')
  expect(screen.queryByText(/No findings|No link health readings/)).toBeNull()
  get.mockResolvedValue({ data: health([line('ether1')]) })
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('No findings on 1 interface.')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()

  get.mockRejectedValue(new Error('down'))
  await queryClient.refetchQueries({ queryKey: ['link-health', 'org', 'd1'] })
  expect(await screen.findByRole('alert')).toHaveTextContent(/^Could not refresh\. Showing what TOD reported at .+\.Retry$/)
  expect(screen.getByText('No findings on 1 interface.')).toBeInTheDocument()
})
