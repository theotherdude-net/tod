import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { InstallHelp } from '../auth/InstallHelp'

it('explains both home screen menus before asking the phone to sign in', () => {
  render(<InstallHelp />)
  const summary = screen.getByText('Add TOD to your home screen')
  expect(summary.closest('details')?.open).toBe(false)
  fireEvent.click(summary)
  expect(summary.closest('details')?.open).toBe(true)
  expect(screen.getByText(/Open as Web App/)).toBeVisible()
  expect(screen.getByText(/Install and create shortcut/)).toBeVisible()
  expect(screen.getByText(/Use desktop/)).toBeVisible()
})
