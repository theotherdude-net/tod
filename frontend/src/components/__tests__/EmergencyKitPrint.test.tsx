import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { EmergencyKitDialog } from '../auth/EmergencyKitDialog'

const email = 'office+test@example.test'
const key = 'SAMPLE-ONLY-<code>'
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it.each(['normal', 'delayed', 'missing'])('prints once with a %s popup load event', timing => {
  vi.useFakeTimers()
  const popup = {
    document: document.implementation.createHTMLDocument(),
    onload: null as (() => void) | null,
    print: vi.fn(),
  }
  vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
  render(<EmergencyKitDialog open email={email} secretKey={key} onClose={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Download PDF' }))
  if (timing === 'normal') popup.onload?.()
  expect(popup.print).toHaveBeenCalledTimes(timing === 'normal' ? 1 : 0)
  vi.advanceTimersByTime(600)
  if (timing === 'delayed') popup.onload?.()
  expect(popup.print).toHaveBeenCalledTimes(1)
})
