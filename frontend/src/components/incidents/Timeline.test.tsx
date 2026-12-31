import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Timeline, type TimelineProps } from './Timeline'
import type { Entry } from './timelineWords'

const entry = (more: Partial<Entry>): Entry => ({
  at: '2026-03-01T10:00:00Z', at_source: 'received', kind: 'log', device_id: 'd1', hostname: 'gw-1',
  title: 'link down', severity: null, source_ref: 'ref', ...more,
})
const scene: Entry[] = [
  entry({ at: '2026-03-01T09:58:00Z', kind: 'config_change', title: 'address added', source_ref: 'change-1' }),
  entry({ at: '2026-03-01T10:00:00Z', kind: 'alert', title: 'gw-1 unreachable', severity: 'critical', source_ref: 'alert-1' }),
  entry({ at: '2026-03-01T10:00:05Z', kind: 'log', title: 'ether1 link down', at_source: 'device', late: true, source_ref: 'log-1' }),
  entry({ at: '2026-03-01T10:01:00Z', kind: 'gap', title: 'No polls from gw-1', source_ref: null }),
  entry({ at: '2026-03-01T10:02:00Z', kind: 'trap', title: '', scope_withheld: true, source_ref: null, hostname: 'sw-2', device_id: 'd2' }),
  entry({ at: '2026-03-02T00:30:00Z', kind: 'check', title: 'HTTP check failed', vantage: 'agent east', source_ref: 'check-1' }),
]
const show = (more: Partial<TimelineProps> = {}) => {
  const props: TimelineProps = {
    entries: scene, zone: 'UTC', link: e => (typeof e.source_ref === 'string' ? '/original/' + e.source_ref : null),
    kinds: ['alert', 'config_change', 'log', 'trap', 'check', 'gap'],
    devices: [{ id: 'd1', hostname: 'gw-1' }, { id: 'd2', hostname: 'sw-2' }],
    filters: { kinds: [], device: null }, onFilters: vi.fn(), onOpen: vi.fn(), ...more,
  }
  return { props, ...render(<Timeline {...props} />) }
}
const rows = () => within(screen.getByRole('list', { name: 'Timeline' })).getAllByRole('listitem')
afterEach(cleanup)

it('is a list with one item per entry, in the order given', () => {
  show()
  expect(rows()).toHaveLength(6)
  expect(rows().map(r => r.querySelector('time')!.getAttribute('datetime'))).toEqual(scene.map(e => e.at))
  expect(rows()[1]).toHaveTextContent('10:00:00')
  expect(rows()[1]).toHaveTextContent('Alert')
  expect(rows()[1]).toHaveTextContent('gw-1')
  expect(rows()[1]).toHaveTextContent('gw-1 unreachable')
  expect(rows()[1]).toHaveTextContent('critical')
  expect(screen.queryByRole('img')).toBeNull()
})

it('shows the day once, where it changes', () => {
  show()
  expect(rows().map(r => /Mar \d, 2026/.exec(r.textContent ?? '')?.[0])).toEqual([
    'Mar 1, 2026', undefined, undefined, undefined, undefined, 'Mar 2, 2026',
  ])
})

it('uses the zone it is given', () => {
  show({ zone: 'America/Chicago' })
  expect(rows()[1]).toHaveTextContent('04:00:00')
})

it('marks late arrival, the vantage and a gap in words', () => {
  show()
  expect(rows()[2]).toHaveTextContent('arrived late')
  expect(rows()[1]).not.toHaveTextContent('arrived late')
  expect(rows()[5]).toHaveTextContent('from agent east')
  expect(rows()[3]).toHaveTextContent('No data')
  expect(rows()[3]).toHaveTextContent('No polls from gw-1')
  expect(rows()[3]).toHaveAttribute('data-kind', 'gap')
})

it('says evidence is withheld and offers no link to it', () => {
  show()
  expect(rows()[4]).toHaveTextContent('Trap')
  expect(rows()[4]).toHaveTextContent('sw-2')
  expect(rows()[4]).toHaveTextContent('Withheld: your access does not include this evidence.')
  expect(within(rows()[4]).queryByRole('link')).toBeNull()
})

it('links each row to its original and says when there is none', () => {
  show()
  expect(within(rows()[1]).getByRole('link', { name: 'Open original: Alert, gw-1 unreachable' }))
    .toHaveAttribute('href', '/original/alert-1')
  expect(within(rows()[3]).queryByRole('link')).toBeNull()
})

it('moves with j and k, and the arrow keys, keeping one row in the tab order', async () => {
  show()
  const user = userEvent.setup()
  expect(rows().map(r => r.tabIndex)).toEqual([0, -1, -1, -1, -1, -1])
  act(() => rows()[0].focus())
  await user.keyboard('j')
  expect(rows()[1]).toHaveFocus()
  await user.keyboard('{ArrowDown}')
  expect(rows()[2]).toHaveFocus()
  expect(rows().map(r => r.tabIndex)).toEqual([-1, -1, 0, -1, -1, -1])
  await user.keyboard('k')
  await user.keyboard('{ArrowUp}')
  await user.keyboard('k')
  expect(rows()[0]).toHaveFocus()
  expect(rows().map(r => r.tabIndex)).toEqual([0, -1, -1, -1, -1, -1])
  await user.keyboard('jjjjjjjj')
  expect(rows()[5]).toHaveFocus()
  expect(rows().map(r => r.tabIndex)).toEqual([-1, -1, -1, -1, -1, 0])
})

it('starts at the row it is told to', () => {
  show({ start: 2 })
  expect(rows().map(r => r.tabIndex)).toEqual([-1, -1, 0, -1, -1, -1])
})

it('shows UTC and whose clock it was on the row that has focus, and nowhere else', async () => {
  show()
  expect(screen.queryByText(/UTC/)).toBeNull()
  act(() => rows()[2].focus())
  expect(await within(rows()[2]).findByText('2026-03-01 10:00:05 UTC · device clock')).toBeInTheDocument()
  expect(screen.getAllByText(/UTC/)).toHaveLength(1)
  expect(rows()[2].querySelector('time')).toHaveAttribute('title', '2026-03-01 10:00:05 UTC')
})

it('opens the original with Enter, and does nothing where there is none', async () => {
  const { props } = show()
  const user = userEvent.setup()
  act(() => rows()[1].focus())
  await user.keyboard('{Enter}')
  expect(props.onOpen).toHaveBeenCalledExactlyOnceWith(scene[1], 1)
  act(() => rows()[4].focus())
  await user.keyboard('{Enter}')
  act(() => rows()[3].focus())
  await user.keyboard('{Enter}')
  expect(props.onOpen).toHaveBeenCalledTimes(1)
})

it('leaves Enter on the link itself to the link', async () => {
  const { props } = show()
  const link = within(rows()[1]).getByRole('link')
  // Observe native link activation without asking jsdom to load a new document.
  const follow = vi.fn((event: MouseEvent) => event.preventDefault())
  link.addEventListener('click', follow, { once: true })
  act(() => link.focus())
  await userEvent.setup().keyboard('{Enter}')
  expect(follow).toHaveBeenCalledTimes(1)
  expect(link).toHaveAttribute('href', '/original/alert-1')
  expect(props.onOpen).not.toHaveBeenCalled()
})

it('offers a filter for each kind and for each device, and reports the choice', async () => {
  const { props } = show({ filters: { kinds: ['log'], device: null } })
  const user = userEvent.setup()
  const kinds = screen.getByRole('group', { name: 'Kinds' })
  expect(within(kinds).getAllByRole('checkbox').map(c => (c as HTMLInputElement).checked))
    .toEqual([false, false, true, false, false, false])
  await user.click(within(kinds).getByRole('checkbox', { name: 'Trap' }))
  expect(props.onFilters).toHaveBeenLastCalledWith({ kinds: ['log', 'trap'], device: null })
  await user.click(within(kinds).getByRole('checkbox', { name: 'Log' }))
  expect(props.onFilters).toHaveBeenLastCalledWith({ kinds: [], device: null })
  await user.selectOptions(screen.getByRole('combobox', { name: 'Device' }), 'sw-2')
  expect(props.onFilters).toHaveBeenLastCalledWith({ kinds: ['log'], device: 'd2' })
  expect(within(screen.getByRole('combobox', { name: 'Device' })).getAllByRole('option').map(o => o.textContent))
    .toEqual(['All devices', 'gw-1', 'sw-2'])
})

it('tells an empty window from a filter that matches nothing', async () => {
  const first = show({ entries: [] })
  expect(screen.getByText('No entries in this window.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
  first.unmount()
  const { props } = show({ entries: [], filters: { kinds: ['trap'], device: 'd1' } })
  expect(screen.getByText('No entries match these filters.')).toBeInTheDocument()
  await userEvent.setup().click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(props.onFilters).toHaveBeenLastCalledWith({ kinds: [], device: null })
})

it('says what the server cut short and how many devices it left out', () => {
  show({ truncated: [{ kind: 'log', shown: 200, total: 100000 }], devicesLeftOut: 12 })
  expect(screen.getByText('Log: 200 of 100,000 shown')).toBeInTheDocument()
  expect(screen.getByText('12 more devices are not included.')).toBeInTheDocument()
})

it('says nothing about cuts when there were none', () => {
  show()
  expect(screen.queryByText(/shown$/)).toBeNull()
  expect(screen.queryByText(/not included/)).toBeNull()
})
