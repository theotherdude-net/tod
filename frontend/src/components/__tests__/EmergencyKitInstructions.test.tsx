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

it('distinguishes the Secret Key from MFA recovery and preserves acknowledgment', () => {
  const close = vi.fn()
  render(<EmergencyKitDialog open email={email} secretKey={key} onClose={close} />)
  expect(screen.getByText(key)).toBeVisible()
  expect(screen.getByText(/Keep your password separate/)).toBeVisible()
  expect(screen.getByText(/MFA recovery codes/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'What is a Secret Key?' }))
  expect(screen.getByText(/phone sign-in/i)).toBeVisible()
  const saved = screen.getByRole('button', { name: /I Have Saved My Emergency Kit/ })
  expect(saved).toBeDisabled()
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(saved)
  expect(close).toHaveBeenCalledOnce()
})

it('prints the escaped Secret Key with the sign-in instructions and no password field', () => {
  vi.useFakeTimers()
  const page = document.implementation.createHTMLDocument()
  const print = vi.fn()
  vi.spyOn(window, 'open').mockReturnValue({ document: page, print } as unknown as Window)
  render(<EmergencyKitDialog open email={email} secretKey={key} onClose={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: /Download PDF/ }))
  expect(page.querySelector('.secret-key-value')?.textContent).toBe(key)
  expect(page.body.querySelector('code')).toBeNull()
  const text = page.body.textContent ?? ''
  for (const value of [email, window.location.origin, 'Keep your password separate', 'MFA recovery code',
    'replace a lost passkey', 'cannot unlock', 'phone sign-in']) {
    expect(text).toContain(value)
  }
  expect(text).not.toMatch(/write by hand|only way to recover|no reset mechanism/i)
  expect(page.querySelector('.write-line')).toBeNull()
  vi.advanceTimersByTime(600)
  expect(print).toHaveBeenCalled()
})
