import { it, expect } from 'vitest'
import { activeNames, chartInterface } from '../monitoring/TrafficThreshold'
it('keeps a brief transmit peak at the limit and restores idle interfaces on Show all', () => {
  const point = {
    bucket: '',
    interface: 'quiet',
    max_rx_bps: 1,
    max_tx_bps: null,
    avg_rx_bps: 1,
    avg_tx_bps: null,
  }
  const rows = [point, { ...point, interface: 'burst', max_tx_bps: 1000 }]
  expect([...activeNames(rows, 1000)]).toEqual(['burst'])
  expect([...activeNames(rows, 0)]).toEqual(['quiet', 'burst'])
})

it('prefers plotted rates, respects filters and preserves explicit blank interfaces', () => {
  const empty = {
    bucket: '',
    interface: 'a',
    max_rx_bps: null,
    max_tx_bps: null,
    avg_rx_bps: null,
    avg_tx_bps: null,
  }
  const rows = [
    empty,
    { ...empty, interface: 'b', avg_rx_bps: 0 },
    { ...empty, interface: 'c', avg_tx_bps: 9 },
  ]
  const all = ['a', 'b', 'c']
  expect(chartInterface(rows, all, '')).toBe('c')
  expect(chartInterface(rows, all, 'a')).toBe('a')
  expect(chartInterface(rows, ['a', 'b'], 'c')).toBe('b')
  expect(chartInterface(rows, ['a'], '')).toBe('a')
  expect(chartInterface(rows, [], '')).toBeUndefined()
})
