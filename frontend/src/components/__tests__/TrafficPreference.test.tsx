import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { cleanup, render, screen } from '@testing-library/react'
import { useTrafficThreshold } from '../monitoring/TrafficThreshold'

const key = 'tod.traffic.minimumPeakBps'
const control = () => screen.getByRole('combobox', { name: 'Minimum peak' })

function Threshold() {
  return useTrafficThreshold().control
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  window.localStorage?.removeItem(key)
})

it('keeps the minimum peak in this browser when the chart reopens', async () => {
  const chart = render(<Threshold />)
  expect(control()).toHaveValue('1000')
  await userEvent.selectOptions(control(), '1000000')
  expect(control()).toHaveValue('1000000')
  chart.unmount()
  render(<Threshold />)
  expect(control()).toHaveValue('1000000')
  expect(window.localStorage).toBeInstanceOf(Storage)
  expect(window.localStorage.getItem(key)).toBe('1000000')
})

it('keeps a change in memory when the browser refuses storage', async () => {
  const denied = () => { throw new DOMException('Storage unavailable', 'SecurityError') }
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(denied)
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(denied)
  const chart = render(<Threshold />)
  expect(control()).toHaveValue('1000')
  await userEvent.selectOptions(control(), '0')
  expect(control()).toHaveValue('0')
  expect(Storage.prototype.getItem).toHaveBeenCalledWith(key)
  expect(Storage.prototype.setItem).toHaveBeenCalledWith(key, '0')
  chart.unmount()
  render(<Threshold />)
  expect(control()).toHaveValue('1000')
})
