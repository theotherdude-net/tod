import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { TimeRangeSelector } from '../monitoring/TimeRangeSelector'

it('shows a chosen time as it was chosen, in the browser’s own zone', () => {
  const chosen = vi.fn()
  const view = render(<TimeRangeSelector value="custom" onChange={vi.fn()} onCustomRangeChange={chosen} />)
  fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2026-01-31T14:30' } })
  const [start] = chosen.mock.lastCall!
  expect(start).toBe(new Date('2026-01-31T14:30').toISOString())
  view.rerender(<TimeRangeSelector value="custom" onChange={vi.fn()} onCustomRangeChange={chosen} customStart={start} />)
  expect(screen.getByLabelText('Start')).toHaveValue('2026-01-31T14:30')
})
