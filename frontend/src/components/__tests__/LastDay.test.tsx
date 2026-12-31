// The woven day: what it asks for, how a quarter hour is read, and that a keyboard can do both.
import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { LastDay } from '@/components/fleet/LastDay'
import { metricsApi, type FleetDay } from '@/lib/api'
import { formatBps } from '@/lib/formatBps'

const go = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => go }))
afterEach(() => { vi.restoreAllMocks(); go.mockClear() })

const device = (id: string, day: string, over = {}): FleetDay['devices'][number] => ({
  id, hostname: 'router-' + id, status: 'online', site_name: 'North', peak_bps: 9000, day: day.padStart(96, '.'), ...over,
})
const show = (devices: FleetDay['devices']) => {
  vi.spyOn(metricsApi, 'fleetDay').mockResolvedValue({ start: '2026-01-01T00:00:00Z', step_minutes: 15, devices })
  return render(<LastDay tenant="org" />)
}

it('says how many stopped responding, for one organization', async () => {
  show([device('a', '3'), device('b', 'xx0'), device('c', 'x')])
  expect(await screen.findByText(/2 devices stopped responding, shown in red/)).toBeVisible()
  expect(metricsApi.fleetDay).toHaveBeenCalledExactlyOnceWith('org')
})

it('reads each kind of quarter hour in words by keyboard, and opens the device', async () => {
  show([device('a', '.0x3'), device('b', '9', { site_name: null })])
  const cloth = await screen.findByRole('img', { name: /2 devices/ })
  cloth.focus()
  // Starts at the newest moment of the first device: up is earlier, right is the next device.
  await userEvent.keyboard('{ArrowUp}')
  expect(screen.getByText(/^router-a, .*: not responding$/)).toBeInTheDocument()
  await userEvent.keyboard('{ArrowUp}')
  expect(screen.getByText(/almost no traffic$/)).toBeInTheDocument()
  await userEvent.keyboard('{ArrowUp}')
  expect(screen.getByText(/no traffic reading$/)).toBeInTheDocument()
  await userEvent.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}')
  expect(screen.getByText(new RegExp('about ' + formatBps(3000) + '$'))).toBeInTheDocument()
  await userEvent.keyboard('{ArrowRight}{ArrowRight}{Enter}')
  expect(screen.getByText(new RegExp('^router-b, .*about ' + formatBps(9000) + '$'))).toBeInTheDocument()
  expect(go).toHaveBeenCalledExactlyOnceWith({ to: '/', search: { device: 'b' } })
})

it('draws nothing for a single device', async () => {
  const { container } = show([device('a', '3')])
  await vi.waitFor(() => expect(metricsApi.fleetDay).toHaveBeenCalled())
  expect(container.querySelector('canvas')).toBeNull()
})

it('says when it could not load, and offers a retry', async () => {
  vi.spyOn(metricsApi, 'fleetDay').mockRejectedValue(new Error('down'))
  render(<LastDay tenant="org" />)
  await userEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  await vi.waitFor(() => expect(metricsApi.fleetDay).toHaveBeenCalledTimes(2))
})

it('says how to read it: what a column is, which way time runs, the hours and the shades', async () => {
  show([device('a', '3'), device('b', '3')])
  expect(await screen.findByText(/^Each column is one device\. Time runs down to now\./)).toBeVisible()
  // A day has each of these once, wherever the viewer is. One within an hour of now gives way to it.
  const times = ['Midnight', '6 am', 'Noon', '6 pm'].filter((t) => screen.queryByText(t))
  expect(times.length).toBeGreaterThanOrEqual(3)
  expect(screen.getByText('Now')).toBeInTheDocument()
  expect(screen.getByText(/Quiet to busy/)).toHaveTextContent('Not responding')
})
